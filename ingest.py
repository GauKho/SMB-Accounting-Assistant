"""Idempotent regulation ingest CLI.

Reads a regulation source file, splits it into structural chunks, and indexes
into a local FAISS store with a SQL record manager for incremental dedupe.

Usage:
    python ingest.py <path>

Stdout: one JSON summary object.
Stderr: errors.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

from config import Settings
from core.amendments import Amendment, amendment_map
from core.rag import normalize_text, split_dieu_khoan


def model_slug(model_name: str) -> str:
    """Deterministic filesystem-safe slug for an embedding model name."""
    slug = re.sub(r"[\W_]+", "_", model_name.lower()).strip("_")
    if not slug:
        raise ValueError(f"Cannot derive model slug from: {model_name!r}")
    return slug


def read_source_text(path: Path) -> str:
    """Read regulation source text from supported file formats."""
    if not path.exists():
        raise FileNotFoundError(f"Source file not found: {path}")

    suffix = path.suffix.lower()
    if suffix in {".txt", ".md"}:
        return path.read_text(encoding="utf-8")

    if suffix == ".pdf":
        try:
            from pypdf import PdfReader
        except Exception as e:  # pragma: no cover - depends on env
            raise RuntimeError(
                "Missing dependency 'pypdf' required to read PDF files."
            ) from e
        reader = PdfReader(str(path))
        pages = [(page.extract_text() or "") for page in reader.pages]
        return "\n".join(pages)

    if suffix == ".docx":
        try:
            from docx import Document as DocxDocument
        except Exception as e:  # pragma: no cover - depends on env
            raise RuntimeError(
                "Missing dependency 'python-docx' required to read DOCX files."
            ) from e
        doc = DocxDocument(str(path))
        return "\n".join(p.text for p in doc.paragraphs)

    raise ValueError(
        f"Unsupported source format '{suffix}' for {path.name}. "
        "Supported: .txt, .md, .pdf, .docx"
    )


# Official file names such as "123_2020_ND-CP_445980" carry the document number.
_DOC_NUMBER_RE = re.compile(r"^(\d+)_(\d{4})_(ND|TT|QD)-([A-Z]+)", re.IGNORECASE)
_DOC_TYPES = {"ND": ("Nghị định", "NĐ"), "TT": ("Thông tư", "TT"), "QD": ("Quyết định", "QĐ")}
_QH_NUMBER_RE = re.compile(r"^(\d+)_(\d{4})_(QH\d+)", re.IGNORECASE)
# A first line that is only the document type ("NGHỊ ĐỊNH") is not a usable name.
_BARE_DOC_TYPES = {"NGHỊ ĐỊNH", "THÔNG TƯ", "QUYẾT ĐỊNH", "LUẬT"}


def derive_source_and_van_ban(path: Path, text: str) -> tuple[str, str]:
    """Derive source id + document name (number from file name, else title line)."""
    source = path.stem.strip() or path.name

    number = _DOC_NUMBER_RE.match(source)
    if number:
        num, year, kind, issuer = number.groups()
        name, abbr = _DOC_TYPES[kind.upper()]
        return source, f"{name} {num}/{year}/{abbr}-{issuer.upper()}"

    # Only the leading title lines; do not scan past legal structure.
    lines = [line.strip() for line in normalize_text(text).splitlines() if line.strip()]

    # "108_2025_QH15_...": a law ("LUẬT" / "QUẢN LÝ THUẾ") or a resolution of the National Assembly.
    qh = _QH_NUMBER_RE.match(source)
    if qh and lines:
        number = f"{qh[1]}/{qh[2]}/{qh[3].upper()}"
        if lines[0].upper() == "LUẬT" and len(lines) > 1:
            return source, f"Luật {lines[1][:1]}{lines[1][1:].lower()} số {number}"
        if lines[0].upper() == "NGHỊ QUYẾT":
            return source, f"Nghị quyết {number}"
    if not lines:
        return source, source
    # Support simple Markdown headings for .md regulation files.
    first = re.sub(r"^#{1,6}\s+", "", lines[0]).strip()
    if not first or re.match(r"^(Điều|Khoản)\s+\d+", first, flags=re.IGNORECASE):
        return source, source
    if first.upper() in _BARE_DOC_TYPES and len(lines) > 1:
        first = f"{first} {lines[1]}"
    return source, first[:200].strip() or source


def build_embeddings(model_name: str, device: str = ""):
    """Build production embeddings. Separated for test monkeypatching."""
    try:
        from langchain_huggingface import HuggingFaceEmbeddings
    except Exception:
        try:
            import warnings

            with warnings.catch_warnings():
                warnings.filterwarnings("ignore", message=".*langchain-community.*")
                from langchain_community.embeddings import HuggingFaceEmbeddings
        except Exception as e:  # pragma: no cover - depends on env
            raise RuntimeError(
                "Missing embedding dependency. Install 'langchain-huggingface' "
                "or 'sentence-transformers' to use embedding model "
                f"'{model_name}'."
            ) from e
    try:
        return HuggingFaceEmbeddings(
            model_name=model_name,
            model_kwargs={"local_files_only": True, **({"device": device} if device else {})},
        )
    except Exception as e:  # pragma: no cover - depends on env/model
        raise RuntimeError(
            f"Failed to load embedding model '{model_name}': {e}"
        ) from e


def _as_embeddings(embeddings):
    """Accept a LangChain Embeddings instance or a duck-typed embedder."""
    try:
        from langchain_core.embeddings import Embeddings
    except Exception:  # pragma: no cover
        return embeddings

    if isinstance(embeddings, Embeddings):
        return embeddings
    if hasattr(embeddings, "embed_documents") and hasattr(embeddings, "embed_query"):
        return _DuckEmbeddings(embeddings, Embeddings)
    return embeddings


def _DuckEmbeddings(inner, base_cls):
    """Create a small adapter for duck-typed embeddings (e.g. test fakes)."""

    class _Adapter(base_cls):
        def __init__(self, wrapped):
            self._wrapped = wrapped

        def embed_documents(self, texts: list[str]) -> list[list[float]]:
            return self._wrapped.embed_documents(texts)

        def embed_query(self, text: str) -> list[float]:
            return self._wrapped.embed_query(text)

    return _Adapter(inner)


def _sqlite_url(db_path: Path) -> str:
    # SQLAlchemy expects forward slashes in sqlite URLs.
    return f"sqlite:///{db_path.resolve().as_posix()}"


def _load_or_create_faiss(store_dir: Path, embeddings):
    """Load existing FAISS store or create an empty one for first ingest."""
    import warnings

    with warnings.catch_warnings():
        warnings.filterwarnings("ignore", message=".*langchain-community.*")
        from langchain_community.vectorstores import FAISS
        from langchain_community.docstore.in_memory import InMemoryDocstore

    index_file = store_dir / "index.faiss"
    if index_file.exists():
        # Project-owned local file only.
        return FAISS.load_local(
            str(store_dir),
            embeddings=embeddings,
            allow_dangerous_deserialization=True,
        )

    import faiss

    probe = embeddings.embed_query("dimension probe")
    dimension = len(probe)
    index = faiss.IndexFlatL2(dimension)
    return FAISS(
        embedding_function=embeddings,
        index=index,
        docstore=InMemoryDocstore({}),
        index_to_docstore_id={},
    )


def _read_corpus_version(store_dir: Path) -> int:
    version_file = store_dir / "corpus_version"
    if not version_file.exists():
        return 0
    raw = version_file.read_text(encoding="utf-8").strip()
    try:
        return int(raw)
    except ValueError:
        return 0


def _bump_corpus_version(store_dir: Path) -> int:
    new_version = _read_corpus_version(store_dir) + 1
    version_file = store_dir / "corpus_version"
    version_file.write_text(str(new_version), encoding="utf-8")
    return new_version


def _build_documents(
    chunks: list[dict],
    amendments: dict[tuple[str, str], Amendment] | None = None,
) -> list:
    from langchain_core.documents import Document

    docs = []
    for chunk in chunks:
        metadata = {
            "chunk_id": chunk["chunk_id"],
            "source": chunk["source"],
            "van_ban": chunk["van_ban"],
            "dieu": chunk["dieu"],
            "ten_dieu": chunk["ten_dieu"],
            "khoan": chunk["khoan"],
            "extra": chunk.get("extra"),
        }
        # Keys only on amending khoản: plain chunks keep their old hash and are not re-embedded.
        amendment = (amendments or {}).get((chunk["dieu"], chunk["khoan"]))
        if amendment:
            metadata["sua_doi_van_ban"] = amendment["van_ban_dich"]
            metadata["sua_doi"] = [dict(t) for t in amendment["targets"]]
        docs.append(Document(page_content=chunk["text"], metadata=metadata))
    return docs


def ingest_file(path: str) -> dict:
    """Ingest a regulation source file into the local FAISS index.

    Idempotent: re-ingesting the same unchanged file skips existing chunks.
    """
    settings = Settings()
    source_path = Path(path)
    if not source_path.exists():
        raise FileNotFoundError(f"Source file not found: {source_path}")

    text = read_source_text(source_path)
    source, van_ban = derive_source_and_van_ban(source_path, text)

    chunks = split_dieu_khoan(
        text,
        source=source,
        van_ban=van_ban,
        max_chars=settings.rag_max_chunk_chars,
    )
    if not chunks:
        raise ValueError(
            f"No regulation chunks found in {source_path.name}. "
            "Expected at least one 'Điều ...' section."
        )

    docs = _build_documents(chunks, amendment_map(text))

    slug = model_slug(settings.embed_model)
    base_dir = Path(settings.vector_store_dir)
    store_dir = base_dir / slug
    store_dir.mkdir(parents=True, exist_ok=True)

    records_db = base_dir / "records.db"
    records_db.parent.mkdir(parents=True, exist_ok=True)

    embeddings = _as_embeddings(build_embeddings(settings.embed_model))
    vectorstore = _load_or_create_faiss(store_dir, embeddings)

    from langchain_classic.indexes import SQLRecordManager, index

    namespace = f"rules/{slug}"
    record_manager = SQLRecordManager(namespace, db_url=_sqlite_url(records_db))
    record_manager.create_schema()

    result = index(
        docs,
        record_manager=record_manager,
        vector_store=vectorstore,
        # scoped_full cleans up after all batches; "incremental" cleans per 100-doc batch and
        # deletes the same source's later batches, so a >100-chunk decree re-embedded every run.
        cleanup="scoped_full",
        source_id_key="source",
        key_encoder="sha256",
    )

    # Save FAISS then bump corpus_version after successful save.
    vectorstore.save_local(str(store_dir), index_name="index")
    corpus_version = _bump_corpus_version(store_dir)

    return {
        "num_added": result["num_added"],
        "num_updated": result["num_updated"],
        "num_skipped": result["num_skipped"],
        "num_deleted": result["num_deleted"],
        "source": source,
        "model": settings.embed_model,
        "van_ban": van_ban,
        "chunks": len(docs),
        "corpus_version": corpus_version,
        "vector_store_dir": str(store_dir),
    }


def remove_source(source: str) -> dict:
    """Delete every chunk of one source (file stem, e.g. a repealed decree) from the index.

    Keeps FAISS, the record manager and corpus_version consistent; the source file is untouched.
    """
    settings = Settings()
    slug = model_slug(settings.embed_model)
    base_dir = Path(settings.vector_store_dir)
    store_dir = base_dir / slug
    if not (store_dir / "index.faiss").exists():
        raise FileNotFoundError(f"No index at {store_dir}")

    from langchain_classic.indexes import SQLRecordManager

    record_manager = SQLRecordManager(f"rules/{slug}", db_url=_sqlite_url(base_dir / "records.db"))
    keys = record_manager.list_keys(group_ids=[source])
    if keys:
        vectorstore = _load_or_create_faiss(store_dir, _as_embeddings(build_embeddings(settings.embed_model)))
        vectorstore.delete(keys)
        vectorstore.save_local(str(store_dir), index_name="index")
        record_manager.delete_keys(keys)
        corpus_version = _bump_corpus_version(store_dir)
    else:
        corpus_version = _read_corpus_version(store_dir)
    return {"source": source, "num_deleted": len(keys), "corpus_version": corpus_version}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Ingest a regulation source file into the local RAG index."
    )
    parser.add_argument(
        "path",
        help="Path to regulation source file (.txt, .md, .pdf, .docx)",
    )
    parser.add_argument(
        "--remove",
        action="store_true",
        help="Remove this source (file stem) from the index instead of ingesting it",
    )
    args = parser.parse_args(argv)

    try:
        result = remove_source(Path(args.path).stem) if args.remove else ingest_file(args.path)
    except Exception as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1

    print(json.dumps(result, ensure_ascii=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

from core.errors import DomainError


def test_domain_error_exposes_code_and_message():
    err = DomainError("BAD_URI", "URI không hợp lệ")

    assert err.code == "BAD_URI"
    assert str(err) == "URI không hợp lệ"
    assert isinstance(err, Exception)

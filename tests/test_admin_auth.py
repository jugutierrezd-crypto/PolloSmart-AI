import pytest

from dashboard.auth import make_password_hash, verify_password


def test_configured_password_and_malformed_configuration():
    encoded = make_password_hash('Frase privada para la prueba')
    assert verify_password('Frase privada para la prueba', encoded)
    assert not verify_password('incorrecta', encoded)
    assert not verify_password('Frase privada para la prueba', '')
    assert not verify_password('Frase privada para la prueba', 'scrypt$zz$00')
    assert not verify_password('x' * 1025, encoded)
    with pytest.raises(ValueError):
        make_password_hash('short')

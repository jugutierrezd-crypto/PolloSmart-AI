"""Local dashboard password verifier and interactive hash generator."""
import hashlib
import hmac
import secrets
from getpass import getpass


def _derive(password, salt):
    return hashlib.scrypt(password.encode(), salt=salt, n=2**15, r=8, p=1, dklen=32,
                          maxmem=64 * 1024 * 1024)


def make_password_hash(password):
    if not 14 <= len(password) <= 1024:
        raise ValueError('Usá una contraseña de 14 a 1024 caracteres.')
    salt = secrets.token_bytes(16)
    return f'scrypt${salt.hex()}${_derive(password, salt).hex()}'


def verify_password(password, encoded):
    if len(password) > 1024 or len(encoded) != 104:
        return False
    try:
        scheme, salt, digest = encoded.split('$')
        salt, digest = bytes.fromhex(salt), bytes.fromhex(digest)
    except ValueError:
        return False
    return (scheme == 'scrypt' and len(salt) == 16 and len(digest) == 32
            and hmac.compare_digest(_derive(password, salt), digest))


if __name__ == '__main__':
    first = getpass('Contraseña administrativa: ')
    try:
        if first != getpass('Repetí la contraseña: '):
            raise ValueError('Las contraseñas no coinciden.')
        print(make_password_hash(first))
    except ValueError as exc:
        raise SystemExit(str(exc)) from None

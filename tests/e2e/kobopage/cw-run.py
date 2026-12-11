# KOBOPAGE e2e: start Calibre-Web 0.6.27 under the venv's python 3.9 (Xcode CLT, LibreSSL: no
# hashlib.scrypt, werkzeug 3's default password hash). Only the admin user's hash needs it;
# pbkdf2:sha256 instead. The Kobo sync API authenticates by token, not by password.
import sys
import werkzeug.security as ws
_orig = ws.generate_password_hash
def _pbkdf2(password, method='pbkdf2:sha256', salt_length=16):
    return _orig(password, 'pbkdf2:sha256', salt_length)
ws.generate_password_hash = _pbkdf2
from calibreweb.__main__ import main
sys.argv[0] = 'cps'
sys.exit(main())

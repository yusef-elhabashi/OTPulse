# Security

## Scope

OTPulse is an analysis tool for one computer. It never writes to a plant and sends no telemetry. The dashboard loads nothing from the internet.

## Accounts

- There is no default account. The first start asks for the administrator.
- Passwords are stored as Argon2id hashes. They need 12 to 128 characters, at least 5 different ones, and must not contain the username or a common password word.
- Five wrong passwords lock an account for 15 minutes. The message is the same for wrong, unknown and locked accounts.
- An administrator sets a temporary password for new users. They must replace it at the first sign-in.
- The last active administrator cannot be removed.

## Roles

| Permission | Viewer | Engineer | Administrator |
|---|:-:|:-:|:-:|
| View dashboards and results, create reports | ✓ | ✓ | ✓ |
| Import logs, run the analysis and simulations | | ✓ | ✓ |
| Edit equipment, thresholds and rules | | ✓ | ✓ |
| Manage users and sessions, read the audit trail | | | ✓ |
| Display, backup and OPC UA settings, delete imported data | | | ✓ |

The application service checks permissions, so hiding a button is never the only protection.

## Sessions

- The session token is random (256 bits) and travels in an HttpOnly cookie with SameSite=Strict. The database stores only its SHA-256 hash.
- A session ends after 30 minutes without use, after 12 hours, at sign-out, and when the role or password changes.
- Without a valid session, the server delivers only the sign-in pages.

## Web server

- It listens on `127.0.0.1` and answers only to known host names, which stops DNS rebinding.
- A content security policy allows scripts, styles and images from this server only. Streamlit requires inline and evaluated scripts, so the policy cannot forbid those.
- For use in a network, put a reverse proxy with TLS in front, and set `OTPULSE_BIND_ADDRESS` and `OTPULSE_ALLOWED_HOSTS`. This setup was not tested.

## Files and data

- Uploads are limited to 50 MB and 500,000 rows. They are read as text and never executed. XML inside Excel files is parsed with protection against entity attacks.
- Text that a spreadsheet could read as a formula is neutralised in CSV and Excel exports.
- Every change is written to the audit trail, with user, action and time. The application offers no way to edit it.
- The database file is not encrypted. Anyone who can read the `data` folder can read the alarm data. Protect the folder with Windows permissions or disk encryption.

## Known limits

| Limit | Effect |
|---|---|
| Sign-out is a link (GET) | A page on the same site could sign a user out. SameSite=Strict blocks other sites |
| The password change form has no lockout | It needs a signed-in session first; failed attempts are in the audit trail |
| The command line asks for no password | Whoever can run it can already read the database file |
| OPC UA uses no encryption | Use it only in a trusted network. The adapter can only read |

## Settings

| Environment variable | Default |
|---|---|
| `OTPULSE_HOME` | The project folder |
| `OTPULSE_BIND_ADDRESS` | `127.0.0.1` |
| `OTPULSE_ALLOWED_HOSTS` | Empty; a JSON list such as `["alarms.example.com"]` |
| `OTPULSE_SESSION_IDLE_MINUTES` | 30 |
| `OTPULSE_SESSION_MAX_HOURS` | 12 |
| `OTPULSE_MAX_UPLOAD_MB` | 50 |
| `OTPULSE_MAX_IMPORT_ROWS` | 500000 |
| `OTPULSE_LOG_LEVEL` | `INFO` |

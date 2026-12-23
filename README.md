# MailForge (Desktop App)

Minimal Python + PyWebView + Flask + SQLite desktop email marketing app.

![MailForge screenshot](docs/screenshot.png)

![MailForge demo](docs/demo.gif)

## Run

Copy and paste:

```bash
pip install -r requirements.txt
python app.py
```

Opens a native window titled "MailForge" (1280x800, min 1024x700).

On Linux, if the window does not open, install WebKit2GTK or use Qt/PySide6:

```bash
sudo apt install python3-gi gir1.2-webkit2-4.1
```

Or:

```bash
pip install PySide6
PYWEBVIEW_GUI=qt python app.py
```

## Environment

Optional: `MAILFORGE_DB` (SQLite path), `SECRET_KEY`. SMTP is configured in-app via Settings.

## File structure

Single `app.py` plus 6 templates, 2 CSS, 2 JS, 3 SVGs.

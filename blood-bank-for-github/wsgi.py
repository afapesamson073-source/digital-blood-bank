"""Entry point for hosting services (PythonAnywhere, Render, waitress, gunicorn).

    waitress-serve --port=8000 wsgi:application      (Windows)
    gunicorn wsgi:application                         (Linux)
"""
from bloodbank import create_app

application = app = create_app()

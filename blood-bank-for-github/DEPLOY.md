# Putting the Digital Blood Bank online for free (PythonAnywhere)

PythonAnywhere has a free plan that runs Flask sites. Your site will be at
`https://YOURNAME.pythonanywhere.com`. You don't need a card. The free plan asks you to log in once every 3 months and click "Run until 3 months from today" to keep the site running.

## 1. Create the account (you do this)

Sign up at https://www.pythonanywhere.com and choose **Beginner (free)**.
The username you pick becomes your web address.

## 2. Upload the code

1. A ready-made zip is on your Desktop: **digital-blood-bank-upload.zip**. It contains no database or passwords.
2. On PythonAnywhere open **Files** and upload the zip into `/home/YOURNAME/`.
3. Open **Consoles > Bash** and run:

   ```bash
   unzip digital-blood-bank-upload.zip
   cd digital-blood-bank
   ls            # you should see run.py, wsgi.py, bloodbank, ...
   ```

## 3. Install the libraries

In the same Bash console:

```bash
mkvirtualenv bloodbank --python=python3.11
pip install -r requirements.txt
```

## 4. Settings file (secret key)

Still in the console, create the `.env` file with a random secret key:

```bash
python -c "import secrets; print('SECRET_KEY=' + secrets.token_hex(32))" > .env
echo "SESSION_COOKIE_SECURE=1" >> .env
echo "SITE_URL=https://YOURNAME.pythonanywhere.com" >> .env
```

Optional: to send real emails, add `MAIL_USERNAME` and `MAIL_PASSWORD` lines as described in the README (*Turning on real email alerts*). PythonAnywhere's free plan allows sending through Gmail.

## 5. Create the database

```bash
flask --app run seed            # sample data, so you can demo it
flask --app run create-admin    # your own admin login (recommended)
```

Before real use, deactivate the demo admin account (`admin@bloodbank.local`), or don't run `seed`.

## 6. Create the web app

1. Open the **Web** tab and click **Add a new web app**, then **Manual configuration** (not "Flask"), then **Python 3.11**.
2. Under **Virtualenv** enter: `/home/YOURNAME/.virtualenvs/bloodbank`
3. Under **Code**, click the **WSGI configuration file** link. Delete everything in it and paste:

   ```python
   import sys
   path = "/home/YOURNAME/digital-blood-bank"
   if path not in sys.path:
       sys.path.insert(0, path)

   from wsgi import application
   ```

   Click **Save**.
4. Under **Static files** add: URL `/static/`, Directory `/home/YOURNAME/digital-blood-bank/bloodbank/static`
5. Turn **Force HTTPS** on.
6. Click the green **Reload** button at the top, then open `https://YOURNAME.pythonanywhere.com`.

Replace `YOURNAME` with your PythonAnywhere username everywhere.

## Updating the site later

Upload the changed files (or a new zip), then press **Reload** on the Web tab. New database columns are added automatically when the site starts; your data is kept.

## If something goes wrong

On the **Web** tab, open the **Error log** link. The last lines say what failed. The most common causes:
- a wrong folder name in the WSGI file;
- forgetting `pip install -r requirements.txt` inside the virtualenv.

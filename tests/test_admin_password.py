"""Admin password: flask reset-admin-password and the "Forgot password?" pages. Run from the repo root with:
  pipenv run python -m unittest discover -s tests -t .
Throwaway SQLite; email is mocked, nothing real is sent."""
import os
import re
import sys
import tempfile
import unittest
from unittest.mock import patch

_workdir = tempfile.mkdtemp(prefix="tcc-adminpw-tests-")
os.environ.update(
    DATABASE_URL=f"sqlite:///{_workdir}/test.db", FLASK_APP_KEY="test-key", JWT_SECRET_KEY="test-jwt-key",
    BACKEND_URL="https://api.test", FRONTEND_URL="https://site.test", GMAIL="", GMAIL_PASSWORD="",
    ENV="test", FLASK_DEBUG="0", EMAIL_SENDER="off",
)
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))

from werkzeug.security import generate_password_hash, check_password_hash  # noqa: E402
from app import app  # noqa: E402
from api.extensions import limiter  # noqa: E402
from api.models import db, User, SiteSettings  # noqa: E402
from api import admin as admin_module  # noqa: E402

assert app.config["SQLALCHEMY_DATABASE_URI"].startswith("sqlite")


def csrf(html):
    return re.search(r'name="csrf_token" value="([^"]+)"', html).group(1)


class AdminPasswordTests(unittest.TestCase):
    def setUp(self):
        self.ctx = app.app_context()
        self.ctx.push()
        limiter.enabled = False
        db.drop_all()
        db.create_all()
        SiteSettings.get()
        self.admin = User(email="boss@test.org", password=generate_password_hash("old-password"), role="admin")
        self.member = User(email="member@test.org", password=generate_password_hash("old-password"))
        db.session.add_all([self.admin, self.member])
        db.session.commit()
        self.sent = []
        p = patch("api.send_email.send_email", side_effect=lambda **kw: self.sent.append(kw))
        p.start()
        self.addCleanup(p.stop)

    def tearDown(self):
        db.session.remove()
        self.ctx.pop()

    def password_is(self, user, password):
        db.session.expire_all()
        return check_password_hash(db.session.get(User, user.id).password, password)

    # flask reset-admin-password

    def test_cli_resets_password_and_restores_admin(self):
        self.admin.role, self.admin.is_suspended = "member", True
        db.session.commit()
        r = app.test_cli_runner().invoke(args=["reset-admin-password", "Boss@test.org"],
                                         input="brand-new-pw\nbrand-new-pw\n")
        self.assertEqual(r.exit_code, 0, r.output)
        self.assertIn("Password updated for boss@test.org", r.output)
        self.assertNotIn("brand-new-pw", r.output)
        self.assertTrue(self.password_is(self.admin, "brand-new-pw"))
        u = db.session.get(User, self.admin.id)
        self.assertEqual((u.role, u.is_suspended), ("admin", False))

    def test_cli_rejects_short_mismatched_and_unknown(self):
        runner = app.test_cli_runner()
        self.assertNotEqual(runner.invoke(args=["reset-admin-password", "boss@test.org"], input="short\nshort\n").exit_code, 0)
        self.assertNotEqual(runner.invoke(args=["reset-admin-password", "nobody@test.org"], input="x\n").exit_code, 0)
        runner.invoke(args=["reset-admin-password", "boss@test.org"], input="aaaaaaaa\nbbbbbbbb\n")
        self.assertTrue(self.password_is(self.admin, "old-password"))

    # Forgot password pages

    def ask_for_link(self, client, email):
        page = client.get("/admin/forgot-password").get_data(as_text=True)
        return client.post("/admin/forgot-password", data={"csrf_token": csrf(page), "email": email})

    def test_login_page_links_to_forgot_password(self):
        html = app.test_client().get("/admin/login").get_data(as_text=True)
        self.assertIn('href="/admin/forgot-password"', html)

    def test_full_reset_flow_and_link_works_once(self):
        client = app.test_client()
        r = self.ask_for_link(client, "BOSS@test.org")
        self.assertIn("Check your email", r.get_data(as_text=True))
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(self.sent[0]["recipient"], "boss@test.org")
        link = re.search(r"https://api\.test(/admin/reset-password\?token=\S+)", self.sent[0]["body"]).group(1)

        page = client.get(link)
        self.assertEqual(page.status_code, 200)
        token = link.split("token=")[1]
        bad = client.post("/admin/reset-password", data={"csrf_token": csrf(page.get_data(as_text=True)), "token": token,
                                                         "password": "new-password-1", "confirm": "different-1"})
        self.assertIn("not the same", bad.get_data(as_text=True))
        self.assertTrue(self.password_is(self.admin, "old-password"))

        page = client.get(link).get_data(as_text=True)
        r = client.post("/admin/reset-password", data={"csrf_token": csrf(page), "token": token,
                                                       "password": "new-password-1", "confirm": "new-password-1"})
        self.assertEqual(r.status_code, 302)
        self.assertIn("reset=1", r.headers["Location"])
        self.assertTrue(self.password_is(self.admin, "new-password-1"))

        # Used once: the same link no longer works
        again = client.get(link)
        self.assertEqual(again.status_code, 400)
        self.assertIn("expired or was already used", again.get_data(as_text=True))

        # And the new password signs in
        login = client.get("/admin/login?reset=1").get_data(as_text=True)
        self.assertIn("Your password has been changed", login)
        r = client.post("/admin/login", data={"csrf_token": csrf(login), "email": "boss@test.org",
                                              "password": "new-password-1"})
        self.assertEqual(r.status_code, 302)

    def test_no_email_for_members_or_unknown_but_same_answer(self):
        client = app.test_client()
        for email in ("member@test.org", "nobody@test.org"):
            self.assertIn("Check your email", self.ask_for_link(client, email).get_data(as_text=True))
        self.assertEqual(self.sent, [])

    def test_expired_and_member_tokens_rejected(self):
        token = admin_module.make_admin_reset_token(self.admin)
        with patch("api.routes.RESET_TOKEN_MAX_AGE", -1):
            self.assertIsNone(admin_module.user_for_admin_reset_token(token))
        self.assertIsNotNone(admin_module.user_for_admin_reset_token(token))
        # A member-site reset token (different salt) does not work on the admin page
        from api.routes import _reset_serializer
        member_style = _reset_serializer().dumps({"uid": self.admin.id, "ph": self.admin.password[-12:]})
        self.assertIsNone(admin_module.user_for_admin_reset_token(member_style))
        self.assertIsNone(admin_module.user_for_admin_reset_token("garbage"))

    def test_login_says_which_problem(self):
        client = app.test_client()

        def attempt(email, password):
            page = client.get("/admin/login").get_data(as_text=True)
            return client.post("/admin/login", data={"csrf_token": csrf(page), "email": email,
                                                     "password": password}).get_data(as_text=True)

        self.assertIn("Wrong password for boss@test.org", attempt("boss@test.org", "nope-nope"))
        self.assertIn("no account with the email typo@test.org", attempt("typo@test.org", "old-password"))
        self.assertIn("not an administrator (its role is member)", attempt("member@test.org", "old-password"))
        # Without the right password, nothing about the role is shown
        self.assertNotIn("its role is", attempt("member@test.org", "nope-nope"))
        self.admin.is_suspended = True
        db.session.commit()
        self.assertIn("account is suspended", attempt("boss@test.org", "old-password"))

    def test_cli_shows_account_status(self):
        self.admin.role = "member"
        db.session.commit()
        r = app.test_cli_runner().invoke(args=["reset-admin-password", "boss@test.org"],
                                         input="brand-new-pw\nbrand-new-pw\n")
        self.assertIn("role: member  suspended: no", r.output)
        self.assertIn("will be made an active, unsuspended admin", r.output)


if __name__ == "__main__":
    unittest.main()

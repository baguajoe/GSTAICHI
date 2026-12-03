"""Stuck-video alert: videos waiting over an hour for the video worker. Run from the repo root with:
pipenv run python -m unittest discover -s tests -t .   Throwaway SQLite; emails are captured, nothing is sent."""
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from unittest.mock import patch

_workdir = tempfile.mkdtemp(prefix="tcc-watch-tests-")
os.environ.update(
    DATABASE_URL=f"sqlite:///{_workdir}/test.db", FLASK_APP_KEY="test-key", JWT_SECRET_KEY="test-jwt-key",
    BACKEND_URL="https://api.test", FRONTEND_URL="https://site.test", GMAIL="", GMAIL_PASSWORD="",
    ENV="test", FLASK_DEBUG="0", EMAIL_SENDER="off",
)
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))

from app import app  # noqa: E402
from api.extensions import limiter  # noqa: E402
from api.models import db, User, Video, EncodingJob, SiteSettings  # noqa: E402
from api import encoding_watch, member_emails  # noqa: E402
from api.tcc_studio import studio_video  # noqa: E402
from api.tcc_dashboard import dashboard_stats  # noqa: E402

assert app.config["SQLALCHEMY_DATABASE_URI"].startswith("sqlite")
NOW = datetime(2026, 12, 3, 15, 0, 0)


class WatchTests(unittest.TestCase):
    def setUp(self):
        self.ctx = app.app_context()
        self.ctx.push()
        limiter.enabled = False
        db.drop_all()
        db.create_all()
        SiteSettings.get().notification_email = "school@test.org"
        db.session.commit()
        self.sent = []
        p = patch("api.encoding_watch.email", side_effect=lambda to, subject, body: self.sent.append((to, subject, body)) or True)
        p.start()
        self.addCleanup(p.stop)

    def tearDown(self):
        db.session.remove()
        self.ctx.pop()

    def upload(self, title, minutes_ago, job_status="queued", video_status="processing", started_minutes_ago=None):
        v = Video(title=title, slug=title.lower().replace(" ", "-"), status=video_status, master_r2_key="m.mp4")
        db.session.add(v)
        db.session.flush()
        j = EncodingJob(video_id=v.id, status=job_status, created_at=NOW - timedelta(minutes=minutes_ago),
                        started_at=NOW - timedelta(minutes=started_minutes_ago) if started_minutes_ago else None)
        db.session.add(j)
        db.session.commit()
        return v, j

    def test_only_videos_waiting_over_an_hour_unstarted(self):
        old, _ = self.upload("Push hands demo", 60 * 24 * 11)
        self.upload("Just uploaded", 20)
        self.upload("Being encoded", 120, job_status="running", started_minutes_ago=100)
        self.upload("Ready one", 300, job_status="done", video_status="ready")
        self.upload("Retry waiting", 200, started_minutes_ago=90)  # tried before, put back, not started again
        titles = [s["title"] for s in encoding_watch.stalled_summary(NOW)]
        self.assertEqual(titles, ["Push hands demo", "Retry waiting"])
        self.assertEqual(encoding_watch.stalled_summary(NOW)[0]["waiting"], "11 days")
        self.assertTrue(studio_video(old)["stalled"])

    def test_admin_is_emailed_once_per_stuck_video(self):
        self.upload("Push hands demo", 120)
        self.upload("Monkey frolic", 90)
        self.assertEqual(encoding_watch.alert_stalled(NOW), 2)
        self.assertEqual(len(self.sent), 1)
        to, subject, body = self.sent[0]
        self.assertEqual(to, "school@test.org")
        self.assertIn("2 video(s) stuck", subject)
        self.assertIn("Push hands demo", body)
        self.assertIn("tai-chi-company-worker", body)
        self.assertEqual(encoding_watch.alert_stalled(NOW), 0)  # already told
        self.upload("Lecture", 70)
        self.assertEqual(encoding_watch.alert_stalled(NOW), 1)
        self.assertEqual(len(self.sent), 2)

    def test_without_a_notification_email_the_admins_get_it(self):
        SiteSettings.get().notification_email = None
        db.session.add(User(email="admin@test.org", password="x", role="admin"))
        db.session.commit()
        self.upload("Push hands demo", 120)
        encoding_watch.alert_stalled(NOW)
        self.assertEqual(self.sent[0][0], "admin@test.org")

    def test_failed_send_is_tried_again(self):
        _, job = self.upload("Push hands demo", 120)
        with patch("api.encoding_watch.email", return_value=False):
            encoding_watch.alert_stalled(NOW)
        self.assertIsNone(db.session.get(EncodingJob, job.id).stall_alerted_at)

    def test_email_loop_runs_the_check_and_dashboard_shows_it(self):
        self.upload("Push hands demo", 60 * 24)
        member_emails.process_queue(NOW)
        self.assertEqual(len(self.sent), 1)
        self.assertEqual([s["title"] for s in dashboard_stats(NOW)["stalled_videos"]], ["Push hands demo"])


if __name__ == "__main__":
    unittest.main()

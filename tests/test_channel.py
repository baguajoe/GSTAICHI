"""Vincent's Channel: who can watch what, free previews for visitors, the channel list, resume, views, ?ref=
sources and the weekly email. Run from the repo root with:  pipenv run python -m unittest discover -s tests -t .
Throwaway SQLite; nothing real is reached."""
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from unittest.mock import patch

_workdir = tempfile.mkdtemp(prefix="tcc-channel-tests-")
os.environ.update(
    DATABASE_URL=f"sqlite:///{_workdir}/test.db", FLASK_APP_KEY="test-key", JWT_SECRET_KEY="test-jwt-key",
    BACKEND_URL="https://api.test", FRONTEND_URL="https://site.test", GMAIL="", GMAIL_PASSWORD="",
    ENV="test", FLASK_DEBUG="0", EMAIL_SENDER="off",
    MEDIA_TOKEN_SECRET="m" * 40, KEY_ENCRYPTION_SECRET="k" * 40, MEDIA_BASE_URL="https://media.test",
)
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))

from flask_jwt_extended import create_access_token  # noqa: E402
from app import app  # noqa: E402
from api.extensions import limiter  # noqa: E402
from api.models import (db, User, Tier, Video, SiteSettings, PlaybackSession, VideoProgress, VideoView,  # noqa: E402
                        CORNER_SECTION)
from api.key_vault import encrypt_key  # noqa: E402
from api.clean_input import clean_source, note_source  # noqa: E402
from api.tcc_dashboard import signups_by_source  # noqa: E402
from api import member_emails  # noqa: E402
from api.paypal import PayPalError  # noqa: E402

assert app.config["SQLALCHEMY_DATABASE_URI"].startswith("sqlite"), "tests must never run on a real database"
NOW = datetime.utcnow()
KEY = encrypt_key(b"0123456789abcdef")


class Base(unittest.TestCase):
    def setUp(self):
        self.ctx = app.app_context()
        self.ctx.push()
        limiter.enabled = False
        db.drop_all()
        db.create_all()
        settings = SiteSettings.get()
        settings.corner_name = "Vincent's Channel"
        settings.corner_categories = ["Prague Workshop", "Explanation", "Demonstration", "Tip", "Correction", "Q&A", "Other"]
        settings.video_sections = [{"key": "beginner", "label": "Beginner", "tier_rank": 1},
                                   {"key": "advanced", "label": "Advanced", "tier_rank": 3},
                                   {"key": CORNER_SECTION, "label": "Vincent's Channel", "tier_rank": 1}]
        db.session.add_all([Tier(name="Student", rank=1), Tier(name="Advanced", rank=3)])
        db.session.commit()
        self.client = app.test_client()
        self.free = self.member("free@test.org")
        self.paid = self.member("paid@test.org", tier_rank=1, subscription_status="active")

    def tearDown(self):
        db.session.remove()
        self.ctx.pop()

    def member(self, email, **fields):
        user = User(email=email, password="x", is_active=True, **fields)
        db.session.add(user)
        db.session.commit()
        return user

    def video(self, title, section=CORNER_SECTION, days_ago=1, **fields):
        slug = title.lower().replace(" ", "-")
        v = Video(title=title, slug=slug, section=section, tier_rank=fields.pop("tier_rank", 3),
                  is_published=True, status=fields.pop("status", "ready"),
                  hls_master_path=fields.pop("hls_master_path", f"{slug}/master.m3u8"), encryption_key_enc=KEY,
                  publish_at=fields.pop("publish_at", NOW - timedelta(days=days_ago)), duration_seconds=600,
                  short_description=f"About {title}.", **fields)
        db.session.add(v)
        db.session.commit()
        return v

    def auth(self, user):
        return {"Authorization": f"Bearer {create_access_token(identity=user.email)}"}

    def get(self, path, user=None):
        return self.client.get(path, headers=self.auth(user) if user else {})

    def post(self, path, user=None, json=None, headers=None):
        return self.client.post(path, json=json or {}, headers={**(self.auth(user) if user else {}), **(headers or {})})


class AccessTests(Base):
    def test_any_paid_level_watches_the_whole_channel(self):
        v = self.video("Prague day one", tier_rank=3)  # a high level on the video does not matter in the channel
        self.assertEqual(self.post(f"/api/tcc/play/{v.slug}", self.paid).status_code, 200)
        self.assertFalse(self.get(f"/api/tcc/channel/{v.slug}", self.paid).get_json()["locked"])

    def test_free_account_and_visitor_see_locked_cards_and_cannot_play(self):
        v = self.video("Prague day one")
        for user in (self.free, None):
            card = self.get(f"/api/tcc/channel/{v.slug}", user).get_json()
            self.assertTrue(card["locked"])
            self.assertEqual(card["title"], "Prague day one")
            self.assertNotIn("url", card)
            self.assertNotIn("hls_master_path", card)
        self.assertEqual(self.post(f"/api/tcc/play/{v.slug}", self.free).status_code, 403)
        self.assertEqual(self.post(f"/api/tcc/play/{v.slug}").status_code, 401)
        self.assertEqual(PlaybackSession.query.count(), 0)

    def test_free_preview_plays_for_free_accounts_and_visitors(self):
        v = self.video("Silk reeling tip", is_free_sample=True)
        self.assertFalse(self.get(f"/api/tcc/channel/{v.slug}").get_json()["locked"])
        self.assertEqual(self.post(f"/api/tcc/play/{v.slug}", self.free).status_code, 200)
        r = self.post(f"/api/tcc/play/{v.slug}")
        self.assertEqual(r.status_code, 200)
        info = r.get_json()
        self.assertIsNone(info["watermark_text"])
        self.assertTrue(info["url"].startswith("https://media.test/silk-reeling-tip/master.m3u8?t="))
        session = db.session.get(PlaybackSession, info["session_id"])
        self.assertIsNone(session.user_id)

        # hls.js: the key with the session header and no sign-in
        key = self.client.get(f"/api/tcc/key/{v.slug}", headers={"X-Playback-Session": info["session_id"]})
        self.assertEqual(key.status_code, 200)
        self.assertEqual(key.data, b"0123456789abcdef")
        self.assertEqual(self.post(f"/api/tcc/heartbeat/{info['session_id']}", json={"position": 30}).status_code, 200)
        self.assertEqual(VideoProgress.query.count(), 0)  # visitors have no place to remember
        self.assertEqual(self.post(f"/api/tcc/stop/{info['session_id']}").status_code, 200)
        self.assertFalse(db.session.get(PlaybackSession, info["session_id"]).is_active)

    def test_visitor_session_stops_when_the_preview_is_unmarked(self):
        v = self.video("Silk reeling tip", is_free_sample=True)
        session_id = self.post(f"/api/tcc/play/{v.slug}").get_json()["session_id"]
        v.is_free_sample = False
        db.session.commit()
        self.assertEqual(self.client.get(f"/api/tcc/key/{v.slug}", headers={"X-Playback-Session": session_id}).status_code, 403)
        self.assertEqual(self.post(f"/api/tcc/heartbeat/{session_id}").status_code, 403)

    def test_free_lessons_outside_the_channel_still_need_an_account(self):
        v = self.video("Beginner lesson one", section="beginner", tier_rank=1, is_free_sample=True)
        self.assertEqual(self.post(f"/api/tcc/play/{v.slug}").status_code, 401)
        self.assertEqual(self.post(f"/api/tcc/play/{v.slug}", self.free).status_code, 200)

    def test_a_member_session_still_needs_its_member(self):
        v = self.video("Prague day one")
        session_id = self.post(f"/api/tcc/play/{v.slug}", self.paid).get_json()["session_id"]
        self.assertEqual(self.post(f"/api/tcc/heartbeat/{session_id}").status_code, 401)
        self.assertEqual(self.post(f"/api/tcc/heartbeat/{session_id}", self.free).status_code, 404)
        self.assertEqual(self.client.get(f"/api/tcc/key/{v.slug}", headers={"X-Playback-Session": session_id}).status_code, 401)
        self.assertEqual(self.post(f"/api/tcc/stop/{session_id}", self.free).status_code, 404)

    def test_suspended_member_cannot_watch_previews(self):
        v = self.video("Silk reeling tip", is_free_sample=True)
        self.free.is_suspended = True
        db.session.commit()
        self.assertEqual(self.post(f"/api/tcc/play/{v.slug}", self.free).status_code, 403)


class ChannelListTests(Base):
    def test_list_filters_searches_sorts_and_pages(self):
        a = self.video("Prague workshop day one", days_ago=10, category="Prague Workshop", views=5)
        b = self.video("Push hands explained", days_ago=2, category="Explanation", views=50,
                       long_description="<p>Rooting and yielding</p>")
        c = self.video("Single whip tip", days_ago=1, category="Tip", is_free_sample=True)
        self.video("Beginner lesson", section="beginner")  # not in the channel
        self.video("Waiting", status="placeholder", hls_master_path=None)  # no video file yet
        self.video("Later", publish_at=NOW + timedelta(days=3))  # scheduled

        data = self.get("/api/tcc/channel").get_json()
        self.assertEqual([v["slug"] for v in data["videos"]], [c.slug, b.slug, a.slug])
        self.assertEqual(data["channel"]["video_count"], 3)
        self.assertEqual(data["channel"]["name"], "Vincent's Channel")
        self.assertEqual([v["locked"] for v in data["videos"]], [False, True, True])
        self.assertTrue(data["videos"][0]["is_new"])
        self.assertFalse(data["videos"][2]["is_new"])

        oldest = self.get("/api/tcc/channel?sort=oldest").get_json()["videos"]
        self.assertEqual(oldest[0]["slug"], a.slug)
        viewed = self.get("/api/tcc/channel?sort=views").get_json()["videos"]
        self.assertEqual([v["slug"] for v in viewed][:2], [b.slug, a.slug])

        self.assertEqual([v["slug"] for v in self.get("/api/tcc/channel?category=Tip").get_json()["videos"]], [c.slug])
        self.assertEqual([v["slug"] for v in self.get("/api/tcc/channel?q=yielding").get_json()["videos"]], [b.slug])
        self.assertEqual([v["slug"] for v in self.get("/api/tcc/channel?q=PRAGUE%20day").get_json()["videos"]], [a.slug])
        self.assertEqual(self.get("/api/tcc/channel?q=100%25").get_json()["total"], 0)

        page = self.get("/api/tcc/channel?limit=2").get_json()
        self.assertTrue(page["has_more"])
        rest = self.get("/api/tcc/channel?limit=2&offset=2").get_json()
        self.assertFalse(rest["has_more"])
        self.assertEqual([v["slug"] for v in rest["videos"]], [a.slug])

    def test_up_next_puts_the_same_category_first(self):
        main = self.video("Prague day one", days_ago=5, category="Prague Workshop")
        newer_tip = self.video("A tip", days_ago=1, category="Tip")
        same = self.video("Prague day two", days_ago=4, category="Prague Workshop")
        up_next = self.get(f"/api/tcc/channel/{main.slug}", self.paid).get_json()["up_next"]
        self.assertEqual([v["slug"] for v in up_next], [same.slug, newer_tip.slug])

    def test_library_cards_lock_channel_videos_by_paid_level_only(self):
        v = self.video("Prague day one", tier_rank=3)
        cards = {c["slug"]: c for c in self.get("/api/tcc/videos", self.paid).get_json()["videos"]}
        self.assertFalse(cards[v.slug]["locked"])


class ResumeAndViewTests(Base):
    def test_resume_where_the_member_stopped_and_red_bar(self):
        v = self.video("Prague day one")
        first = self.post(f"/api/tcc/play/{v.slug}", self.paid).get_json()
        self.assertEqual(first["resume_from"], 0)
        self.post(f"/api/tcc/heartbeat/{first['session_id']}", self.paid, json={"position": 120})
        self.post(f"/api/tcc/stop/{first['session_id']}", self.paid, json={"position": 150})
        second = self.post(f"/api/tcc/play/{v.slug}", self.paid).get_json()
        self.assertEqual(second["resume_from"], 150)
        card = self.get("/api/tcc/channel", self.paid).get_json()["videos"][0]
        self.assertEqual(card["watched_percent"], 25)
        # Someone else's progress is their own
        self.assertEqual(self.get("/api/tcc/channel", self.free).get_json()["videos"][0]["watched_percent"], 0)

        # Stopped near the end: finished, so it starts from the beginning (and the bar is full)
        self.post(f"/api/tcc/heartbeat/{second['session_id']}", self.paid, json={"position": 590})
        self.assertEqual(self.post(f"/api/tcc/play/{v.slug}", self.paid).get_json()["resume_from"], 0)
        self.assertEqual(self.get("/api/tcc/channel", self.paid).get_json()["videos"][0]["watched_percent"], 100)

    def test_a_view_counts_once_per_member(self):
        v = self.video("Prague day one", is_free_sample=True)
        for _ in range(3):
            self.post(f"/api/tcc/play/{v.slug}", self.paid)
        self.post(f"/api/tcc/play/{v.slug}", self.free)
        self.post(f"/api/tcc/play/{v.slug}")  # a visitor without an account is not counted
        db.session.refresh(v)
        self.assertEqual(v.views, 2)
        self.assertEqual(VideoView.query.count(), 2)
        self.assertEqual(self.get(f"/api/tcc/channel/{v.slug}").get_json()["views"], 2)


class SourceTests(Base):
    def test_clean_source(self):
        self.assertEqual(clean_source(" YouTube "), "youtube")
        self.assertEqual(clean_source("yt clip #3"), "yt-clip-3")
        self.assertIsNone(clean_source("<>"))
        self.assertIsNone(clean_source(None))
        self.assertEqual(len(clean_source("x" * 200)), 40)

    def test_signup_saves_the_ref_and_the_first_one_wins(self):
        r = self.client.post("/api/signup", json={"email": "new@test.org", "password": "longpassword",
                                                  "agree_terms": True, "ref": "YouTube"})
        self.assertEqual(r.status_code, 201)
        user = User.query.filter_by(email="new@test.org").first()
        self.assertEqual(user.signup_source, "youtube")
        note_source(user, "facebook")
        self.assertEqual(user.signup_source, "youtube")

    def test_subscribing_saves_the_ref_on_an_account_without_one(self):
        with patch("api.tcc_payments.paypal.get_subscription", side_effect=PayPalError("PayPal is down")):
            r = self.post("/api/tcc/subscription/confirm", self.free, json={"subscription_id": "I-1", "ref": "youtube"})
        self.assertEqual(r.status_code, 502)
        # Nothing is saved when the confirm does not go through
        db.session.expire_all()
        self.assertIsNone(db.session.get(User, self.free.id).signup_source)

        def active(_id):
            return {"status": "APPROVAL_PENDING", "custom_id": str(self.free.id)}
        with patch("api.tcc_payments.paypal.get_subscription", side_effect=active):
            r = self.post("/api/tcc/subscription/confirm", self.free, json={"subscription_id": "I-1", "ref": "youtube"})
        self.assertEqual(r.status_code, 202)
        db.session.expire_all()
        self.assertEqual(db.session.get(User, self.free.id).signup_source, "youtube")

    def test_dashboard_counts_by_source(self):
        old = NOW - timedelta(days=60)
        self.member("a@test.org", signup_source="youtube")
        self.member("b@test.org", signup_source="youtube", subscribed_at=NOW - timedelta(days=1), tier_rank=1,
                    subscription_status="active")
        self.member("c@test.org", signup_source="youtube", created_at=old, subscribed_at=old)
        self.member("t@test.org", signup_source="youtube", role="teacher")  # staff are not counted
        rows = {r["source"]: r for r in signups_by_source()}
        self.assertEqual(rows["youtube"], {"source": "youtube", "signups_30d": 2, "signups_all": 3,
                                           "paid_30d": 1, "paid_all": 2})
        self.assertEqual(rows["(no ref)"]["signups_all"], 2)  # the two members from setUp
        self.assertEqual(signups_by_source()[-1]["source"], "(no ref)")


class DigestTests(Base):
    def test_channel_videos_get_their_own_section(self):
        lesson = self.video("Beginner lesson", section="beginner", tier_rank=1)
        free = self.video("Silk reeling tip", is_free_sample=True, category="Tip")
        paid = self.video("Prague day one", category="Prague Workshop")
        articles, videos = member_emails.pending_content()
        _, (plain, html), _ = member_emails.digest_email(self.free, articles, videos)
        self.assertIn("VINCENT'S CHANNEL", plain)
        self.assertIn("Vincent&#x27;s Channel", html)
        self.assertIn("https://site.test/tai-chi-company/channel/silk-reeling-tip", plain)
        self.assertIn("https://site.test/tai-chi-company/channel/prague-day-one", plain)
        self.assertIn("Join to watch", plain)
        self.assertIn("Free preview", plain)
        self.assertIn(f"/watch/{lesson.slug}", plain)
        _, (paid_plain, _), _ = member_emails.digest_email(self.paid, articles, videos)
        self.assertNotIn("Join to watch", paid_plain)
        self.assertLess(paid_plain.index("VINCENT'S CHANNEL"), paid_plain.index("NEW VIDEOS"))
        self.assertTrue(free and paid)

    def test_a_scheduled_channel_video_waits_for_its_day(self):
        later = self.video("Prague day two", publish_at=NOW + timedelta(days=2))
        self.assertNotIn(later, member_emails.pending_content()[1])
        self.assertEqual(self.get("/api/tcc/channel").get_json()["total"], 0)
        self.assertEqual(self.post(f"/api/tcc/play/{later.slug}", self.paid).status_code, 404)

        later.publish_at = NOW - timedelta(minutes=1)  # the publish time has passed: live by itself
        db.session.commit()
        self.assertIn(later, member_emails.pending_content()[1])
        self.assertEqual(self.get("/api/tcc/channel").get_json()["total"], 1)
        digest, _ = member_emails.queue_digest("weekly")
        self.assertIn(later.id, digest.video_ids)


class RenameTests(Base):
    def test_old_section_key_is_kept(self):
        self.assertEqual(CORNER_SECTION, "vincents-corner")
        self.assertEqual(self.get("/api/tcc/settings").get_json()["corner_section"], "vincents-corner")


if __name__ == "__main__":
    unittest.main()

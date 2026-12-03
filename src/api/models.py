from flask_sqlalchemy import SQLAlchemy
from datetime import datetime, timedelta
import uuid

db = SQLAlchemy()


# Tai Chi Company roles and subscription states
USER_ROLES = ("member", "teacher", "admin")
SUBSCRIPTION_STATUSES = ("none", "active", "past_due", "cancelled", "expired")


class User(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    email = db.Column(db.String(120), unique=True, nullable=False)
    password = db.Column(db.String(256), nullable=False)
    is_active = db.Column(db.Boolean(), default=True)

    # Tai Chi Company fields
    name = db.Column(db.String(120), nullable=True)
    role = db.Column(db.String(20), nullable=False, default="member", server_default="member")
    tier_rank = db.Column(db.Integer, nullable=False, default=0, server_default="0")  # 0 = free account
    subscription_status = db.Column(db.String(20), nullable=False, default="none", server_default="none")
    paypal_subscription_id = db.Column(db.String(64), nullable=True, index=True)
    current_plan_id = db.Column(db.Integer, db.ForeignKey("plan.id"), nullable=True)
    paid_through = db.Column(db.DateTime, nullable=True)  # access lasts until this date after cancelling
    next_billing_at = db.Column(db.DateTime, nullable=True)  # from PayPal, shown on the account page
    subscribed_at = db.Column(db.DateTime, nullable=True)  # last time the subscription became active (dashboard)
    cancelled_at = db.Column(db.DateTime, nullable=True)  # when the member or PayPal cancelled (dashboard)
    is_founding_member = db.Column(db.Boolean, nullable=False, default=False, server_default=db.false())
    is_suspended = db.Column(db.Boolean, nullable=False, default=False, server_default=db.false())
    # Free access given by an admin (a gift, a scholarship, a PayPal problem). Kept apart from the paid
    # tier so PayPal updates never remove it. granted_until empty = no end date.
    granted_tier_rank = db.Column(db.Integer, nullable=True)
    granted_until = db.Column(db.DateTime, nullable=True)
    suspended_reason = db.Column(db.String(300), nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, server_default=db.func.now())
    last_login_at = db.Column(db.DateTime, nullable=True)
    # Private profile: only the member (and admins) ever see these. There is no member list or directory.
    photo_path = db.Column(db.String(500), nullable=True)  # small picture in the streams bucket (article-private/)
    # "Email me new content": the weekly "New this week" email (the name is from when it was new-video emails only)
    email_new_videos = db.Column(db.Boolean, nullable=False, default=True, server_default=db.true())
    email_answers = db.Column(db.Boolean, nullable=False, default=True, server_default=db.true())
    # When the member agreed to the health disclaimer and the Terms of Use (at sign-up, or in the one-time
    # pop-up for members who joined before it existed)
    agreed_terms_at = db.Column(db.DateTime, nullable=True)
    # Welcome email: due right after sign-up (free), or a little later if the member went on to PayPal
    # (they get the paid welcome as soon as their plan starts, or the free one if they did not pay)
    welcome_due_at = db.Column(db.DateTime, nullable=True)
    welcome_sent_at = db.Column(db.DateTime, nullable=True)
    # Where the member first came from: the ?ref= on the link they arrived with (for example "youtube"),
    # saved when they signed up or subscribed. The first one wins; empty = no ref.
    signup_source = db.Column(db.String(40), nullable=True, index=True)

    current_plan = db.relationship("Plan", foreign_keys=[current_plan_id])

    def __repr__(self):
        return f'<User {self.email}>'

    @property
    def is_staff(self):
        return self.role in ("teacher", "admin")

    @property
    def is_paying_member(self):
        """Any paid (or admin-granted) tier counts. Teachers and admins see everything."""
        if self.is_staff:
            return True
        return (self.tier_rank >= 1 and self.has_active_access) or self.granted_rank >= 1

    @property
    def granted_rank(self):
        """The admin-granted tier, if it has not ended."""
        if not self.granted_tier_rank:
            return 0
        if self.granted_until and self.granted_until <= datetime.utcnow():
            return 0
        return self.granted_tier_rank

    @property
    def has_active_access(self):
        if self.subscription_status == "active":
            return True
        if self.subscription_status == "past_due":
            # PayPal retries a failed payment for a few days; keep access for a week after the paid period
            return self.paid_through is None or self.paid_through + timedelta(days=7) > datetime.utcnow()
        # Cancelled members keep access until the end of the paid period
        if self.subscription_status == "cancelled" and self.paid_through:
            return self.paid_through > datetime.utcnow()
        return False

    @property
    def effective_tier_rank(self):
        if self.is_staff:
            return 999
        return max(self.tier_rank if self.has_active_access else 0, self.granted_rank)

    @property
    def plan_name(self):
        """Short plan label: "Free" for an account without a paid (or admin-given) level."""
        if self.is_staff:
            return self.role.capitalize()
        rank = self.effective_tier_rank
        if rank < 1:
            return "Free"
        tier = Tier.query.filter_by(rank=rank).first()
        name = tier.name if tier else f"Level {rank}"
        return name if self.tier_rank >= rank and self.has_active_access else f"{name} (given by the school)"

    def serialize(self):
        return {
            "id": self.id,
            "email": self.email,
        }

    def serialize_account(self):
        return {
            "id": self.id,
            "email": self.email,
            "name": self.name,
            "role": self.role,
            "tier_rank": self.tier_rank,
            "effective_tier_rank": self.effective_tier_rank,
            "subscription_status": self.subscription_status,
            "current_plan": self.current_plan.serialize() if self.current_plan else None,
            "paid_through": self.paid_through.isoformat() if self.paid_through else None,
            "next_billing_at": self.next_billing_at.isoformat() if self.next_billing_at else None,
            "has_paypal_subscription": bool(self.paypal_subscription_id),
            "is_founding_member": self.is_founding_member,
            "is_paying_member": self.is_paying_member,
            "plan_name": self.plan_name,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "photo_url": self.photo_url,
            "email_new_videos": self.email_new_videos is not False,
            "email_answers": self.email_answers is not False,
            "agreed_terms_at": self.agreed_terms_at.isoformat() if self.agreed_terms_at else None,
        }

    @property
    def photo_url(self):
        """A signed link that opens only this member's own picture, for a few hours."""
        if not self.photo_path:
            return None
        from .rich_text import image_url
        try:
            return image_url(self.photo_path, "profile")
        except Exception:
            return None

class Class(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(200), nullable=False)
    description = db.Column(db.Text, nullable=False)
    date = db.Column(db.Date, nullable=False)
    location = db.Column(db.String(300), nullable=False)

    def __repr__(self):
        return f"<Class {self.name}>"

    def serialize(self):
        return {
            "id": self.id,
            "name": self.name,
            "description": self.description,
            "date": self.date.strftime('%Y-%m-%d'),
            "location": self.location,
        }

class Book(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(200), nullable=False)
    author = db.Column(db.String(100), nullable=False)
    description = db.Column(db.Text, nullable=False)
    price = db.Column(db.Numeric(10, 2), nullable=False)
    publication_date = db.Column(db.Date, nullable=False)
    download_url = db.Column(db.String(2083), nullable=True)
    is_pod_available = db.Column(db.Boolean, default=True)

    def __repr__(self):
        return f"<Book {self.title}>"

    def serialize(self):
        return {
            "id": self.id,
            "title": self.title,
            "author": self.author,
            "description": self.description,
            "price": str(self.price),
            "publication_date": self.publication_date.strftime('%Y-%m-%d'),
            "download_url": self.download_url,
            "is_pod_available": self.is_pod_available,
        }

VIDEO_STATUSES = ("placeholder", "uploading", "processing", "ready", "failed")
# Section key for the teacher's channel ("Vincent's Channel"; the label comes from SiteSettings.corner_name).
# The key is from when it was called Vincent's Corner and must not change: videos use it.
CORNER_SECTION = "vincents-corner"
CHANNEL_NEW_DAYS = 7  # a channel video shows a "New" badge for this many days


class Video(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(200), nullable=False)
    description = db.Column(db.Text, nullable=True)  # legacy field, use short/long_description
    url = db.Column(db.String(2083), nullable=True)  # legacy field, never store public video URLs
    streaming_url = db.Column(db.String(2083), nullable=True)  # legacy field
    duration = db.Column(db.Interval, nullable=True)  # legacy field, use duration_seconds
    is_downloadable = db.Column(db.Boolean, default=False)
    is_streamable = db.Column(db.Boolean, default=True)
    category = db.Column(db.String(100), nullable=True)
    tags = db.Column(db.String(300), nullable=True)
    price = db.Column(db.Float, nullable=False, default=0.0)
    uploaded_at = db.Column(db.DateTime, default=datetime.utcnow)
    views = db.Column(db.Integer, default=0)
    purchases = db.Column(db.Integer, default=0)

    # Tai Chi Company fields
    slug = db.Column(db.String(120), unique=True, nullable=True, index=True)  # also the R2 folder name
    section = db.Column(db.String(40), nullable=True)  # beginner / intermediate / advanced / qigong
    tier_rank = db.Column(db.Integer, nullable=False, default=1, server_default="1")
    short_description = db.Column(db.Text, nullable=True)
    long_description = db.Column(db.Text, nullable=True)
    status = db.Column(db.String(20), nullable=False, default="placeholder", server_default="placeholder")
    failure_reason = db.Column(db.Text, nullable=True)
    master_r2_key = db.Column(db.String(500), nullable=True)
    hls_master_path = db.Column(db.String(500), nullable=True)
    thumbnail_options = db.Column(db.JSON, nullable=True)
    thumbnail_path = db.Column(db.String(500), nullable=True)
    custom_thumbnail_path = db.Column(db.String(500), nullable=True)
    chapters = db.Column(db.JSON, nullable=True)  # [{"start": seconds, "label": "..."}]
    chapters_vtt_path = db.Column(db.String(500), nullable=True)
    # Chapters found automatically (tools/draft_chapters.py), waiting for the teacher to review in the Studio.
    # Members never see these: {"chapters": [{"start", "label", "source", "detail"}], "created_at", "notes"}
    chapters_draft = db.Column(db.JSON, nullable=True)
    encryption_key_enc = db.Column(db.Text, nullable=True)  # AES key encrypted with KEY_ENCRYPTION_SECRET
    duration_seconds = db.Column(db.Integer, nullable=True)
    width = db.Column(db.Integer, nullable=True)  # as shown on screen; upright phone videos are taller than wide
    height = db.Column(db.Integer, nullable=True)
    renditions = db.Column(db.JSON, nullable=True)  # [{"name": "720p", "width": 1280, "height": 720, "video_kbps": 2800}]
    publish_at = db.Column(db.DateTime, nullable=True)
    is_free_sample = db.Column(db.Boolean, nullable=False, default=False, server_default=db.false())
    sort_order = db.Column(db.Integer, nullable=False, default=0, server_default="0")
    is_published = db.Column(db.Boolean, nullable=False, default=False, server_default=db.false())
    # False for videos made inside an article: they play there but are not listed in the Video Library
    show_in_library = db.Column(db.Boolean, nullable=False, default=True, server_default=db.true())
    # Old per-video "Email members about this video?" choice (before the weekly digest): "yes", "no" or empty
    announce_choice = db.Column(db.String(10), nullable=True)
    # When this video went into a "New this week" email (ContentDigest); empty = not emailed yet
    digest_sent_at = db.Column(db.DateTime, nullable=True)
    uploaded_by = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=True)
    # Studio uploads (browser -> taichi-masters, multipart)
    upload_id = db.Column(db.String(1024), nullable=True)
    upload_size = db.Column(db.BigInteger, nullable=True)
    original_filename = db.Column(db.String(300), nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, server_default=db.func.now())
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    uploader = db.relationship("User", foreign_keys=[uploaded_by])

    def __repr__(self):
        return f"<Video {self.title}>"

    @property
    def studio_status(self):
        """Plain-English status for the Teacher Studio."""
        if self.status == "placeholder":
            return "Waiting for video"
        if self.status == "uploading":
            return "Uploading"
        if self.status == "processing":
            return "Processing"
        if self.status == "failed":
            return "Failed"
        if not self.is_published:
            return "Ready"
        if self.publish_at and self.publish_at > datetime.utcnow():
            return "Scheduled"
        return "Published"

    @property
    def is_coming_soon(self):
        return not self.hls_master_path or self.status != "ready"

    @property
    def is_channel(self):
        return self.section == CORNER_SECTION

    @property
    def is_channel_preview(self):
        """A channel video marked "Free preview": anyone can watch it, even without an account."""
        return self.is_channel and bool(self.is_free_sample)

    @property
    def access_rank(self):
        """The plan level needed to watch it. Every paid level includes the whole channel."""
        return 1 if self.is_channel else (self.tier_rank or 1)

    def serialize(self):
        return {
            "id": self.id,
            "title": self.title,
            "description": self.description,
            "url": self.url,
            "streaming_url": self.streaming_url,
            "duration": str(self.duration) if self.duration else None,
            "is_downloadable": self.is_downloadable,
            "is_streamable": self.is_streamable,
            "category": self.category,
            "tags": self.tags.split(',') if self.tags else [],
            "price": self.price,
            "uploaded_at": self.uploaded_at.isoformat() if self.uploaded_at else None,
            "views": self.views,
            "purchases": self.purchases,
        }

    def serialize_card(self):
        """Safe public fields for library cards. Never includes keys or stream paths."""
        return {
            "id": self.id,
            "slug": self.slug,
            "title": self.title,
            "section": self.section,
            "tier_rank": self.tier_rank,
            "category": self.category,
            "short_description": self.short_description,
            "duration_seconds": self.duration_seconds,
            "width": self.width,
            "height": self.height,
            "thumbnail_path": self.custom_thumbnail_path or self.thumbnail_path,
            "is_free_sample": self.is_free_sample,
            "coming_soon": self.is_coming_soon,
            "publish_at": self.publish_at.isoformat() if self.publish_at else None,
            "sort_order": self.sort_order,
            "views": self.views or 0,
        }


class Article(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(200), nullable=False)
    section=db.Column(db.String(100), nullable=True, default="Other")
    # content = db.Column(db.Text(collation='utf8mb4_unicode_ci'), nullable=False)
    content = db.Column(db.Text, nullable=False)
    # Example for PostgreSQL-compatible unicode collation
    # content = db.Column(db.Text().with_variant(db.Text("C.UTF-8"), 'postgresql'), nullable=False)
    author = db.Column(db.String(100), nullable=False)

    # Tai Chi Company member article fields
    members_only = db.Column(db.Boolean, nullable=False, default=False, server_default=db.false())
    is_free = db.Column(db.Boolean, nullable=False, default=False, server_default=db.false())  # anyone can read it in full
    summary = db.Column(db.Text, nullable=True)
    cover_image_path = db.Column(db.String(500), nullable=True)
    cover_position = db.Column(db.String(20), nullable=True)  # CSS object-position for the cover, e.g. "50% 30%"
    category = db.Column(db.String(100), nullable=True)
    status = db.Column(db.String(20), nullable=False, default="published", server_default="published")  # draft / scheduled / published
    publish_at = db.Column(db.DateTime, nullable=True)
    created_by = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=True)
    read_count = db.Column(db.Integer, nullable=False, default=0, server_default="0")
    # The article's number on the old public Articles page (/articles/<id>), so old links still find it
    legacy_id = db.Column(db.Integer, nullable=True, unique=True)
    # When this article went into a "New this week" email (ContentDigest); empty = not emailed yet
    digest_sent_at = db.Column(db.DateTime, nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, server_default=db.func.now())
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    article_photo = db.relationship("ArticlePhoto", back_populates="article", uselist=False)
    article_photos = db.relationship("ArticlePhotos", back_populates="article")

    def __repr__(self):
        return f"<Article {self.title}>"

    def serialize(self):
        return {
            "id": self.id,
            "title": self.title,
            "section": self.section,
            "content": self.content,
            "author": self.author,
            "article_photo": self.article_photo.serialize() if self.article_photo else None,
            "article_photos": [photo.serialize() for photo in self.article_photos],
        }

class ArticlePhoto(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    public_id = db.Column(db.String(500), nullable=False)
    image_url = db.Column(db.String(500), nullable=False)
    article_id = db.Column(db.Integer, db.ForeignKey("article.id"), nullable=False)
    article = db.relationship("Article", back_populates="article_photo", uselist=False)

    def __init__(self, public_id, image_url, article_id):
        self.public_id = public_id
        self.image_url = image_url.strip()
        self.article_id = article_id

    def serialize(self):
        return {
            "id": self.id,
            "image_url": self.image_url
        }
    

class ArticlePhotos(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    public_id = db.Column(db.String(500), nullable=False)
    image_url = db.Column(db.String(500), nullable=False)
    article_id = db.Column(db.Integer, db.ForeignKey("article.id"), nullable=False)
    article = db.relationship("Article", back_populates="article_photos")

    def __init__(self, public_id, image_url, article_id):
        self.public_id = public_id
        self.image_url = image_url.strip()
        self.article_id = article_id

    def serialize(self):
        return {
            "id": self.id,
            "image_url": self.image_url
        }



QUESTION_STATUSES = ("new", "answered")


class Question(db.Model):
    """'Ask Vincent': a paying member's question. The teacher can answer with a short video."""
    __table_args__ = (db.UniqueConstraint("member_video_key", name="uq_question_member_video_key"),)

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False, index=True)
    subject = db.Column(db.String(150), nullable=True)
    question = db.Column(db.Text, nullable=False)
    lesson_video_id = db.Column(db.Integer, db.ForeignKey("video.id", ondelete="SET NULL"), nullable=True)
    video_time = db.Column(db.String(10), nullable=True)  # "12:30" or "1:02:30"
    member_plan = db.Column(db.String(120), nullable=True)  # the member's plan when they asked
    is_corner_idea = db.Column(db.Boolean, nullable=False, default=False, server_default=db.false())
    status = db.Column(db.String(20), nullable=False, default="new", server_default="new")
    answer_video_id = db.Column(db.Integer, db.ForeignKey("video.id", ondelete="SET NULL"), nullable=True)
    answer_note = db.Column(db.Text, nullable=True)  # optional words from the teacher
    created_at = db.Column(db.DateTime, default=datetime.utcnow, server_default=db.func.now(), index=True)
    answered_at = db.Column(db.DateTime, nullable=True)
    member_notified_at = db.Column(db.DateTime, nullable=True)
    # The member's own practice video, in the private masters bucket. See question_videos.py. It is left out of
    # serialize() on purpose: member_video_json() checks who is asking and adds it.
    member_video_key = db.Column(db.String(200), nullable=True)
    member_video_size = db.Column(db.Integer, nullable=True)
    member_video_seconds = db.Column(db.Integer, nullable=True)
    member_video_uploaded_at = db.Column(db.DateTime, nullable=True)
    member_video_deleted_at = db.Column(db.DateTime, nullable=True)

    user = db.relationship("User")
    answer_video = db.relationship("Video", foreign_keys=[answer_video_id])
    lesson_video = db.relationship("Video", foreign_keys=[lesson_video_id])

    def __repr__(self):
        return f"<Question {self.id} {self.status}>"

    def serialize(self, for_staff=False):
        data = {
            "id": self.id,
            "subject": self.subject,
            "question": self.question,
            "lesson": {"slug": self.lesson_video.slug, "title": self.lesson_video.title} if self.lesson_video else None,
            "video_time": self.video_time,
            "status": self.status,
            "answer_note": self.answer_note,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "answered_at": self.answered_at.isoformat() if self.answered_at else None,
            "answer_video": {"slug": self.answer_video.slug, "title": self.answer_video.title,
                             "status": self.answer_video.studio_status} if self.answer_video else None,
        }
        if for_staff:
            data["member"] = {"name": self.user.name, "email": self.user.email} if self.user else None
            data["member_plan"] = self.member_plan
            data["is_corner_idea"] = bool(self.is_corner_idea)
        return data


class SiteSettings(db.Model):
    """Single row holding all branding and contact info, so the app can be reused by other teachers."""
    __tablename__ = "site_settings"
    id = db.Column(db.Integer, primary_key=True)
    app_name = db.Column(db.String(120), nullable=False, default="The Tai Chi Company")
    school_name = db.Column(db.String(200), nullable=False, default="")
    logo_url = db.Column(db.String(500), nullable=True)
    primary_color = db.Column(db.String(20), nullable=False, default="#590d0d")
    contact_phone = db.Column(db.String(50), nullable=True)
    contact_email = db.Column(db.String(120), nullable=True)
    address = db.Column(db.String(300), nullable=True)
    notification_email = db.Column(db.String(120), nullable=True)  # private, never sent to the browser
    copyright_line = db.Column(db.String(300), nullable=True)
    terms_of_service_text = db.Column(db.Text, nullable=True)
    article_categories = db.Column(db.JSON, nullable=True)  # ["Application", "Forms", ...]
    video_sections = db.Column(db.JSON, nullable=True)  # [{"key": "beginner", "label": "Beginner", "tier_rank": 1}, ...]
    teacher_name = db.Column(db.String(120), nullable=False, default="", server_default="")  # "Latest from ...", "Ask ..."
    corner_name = db.Column(db.String(120), nullable=False, default="", server_default="")  # the teacher's short-video section
    corner_categories = db.Column(db.JSON, nullable=True)  # ["Prague Workshop", "Explanation", ...]
    # The channel page's banner: a picture address (wide, about 2560 x 420) and a one-line description
    channel_banner_url = db.Column(db.String(500), nullable=True)
    channel_description = db.Column(db.String(300), nullable=True)
    founding_member_end_date = db.Column(db.DateTime, nullable=True)
    # The moving member email/number over playing videos. Off for now; the code stays so it can be switched back on.
    video_watermark = db.Column(db.Boolean, nullable=False, default=False, server_default=db.false())
    # Refund policy: a full refund if asked within this many days of the first payment
    refund_days = db.Column(db.Integer, nullable=False, default=7, server_default="7")
    # Ask Vincent: how many practice videos one member can send in a calendar month
    question_videos_per_month = db.Column(db.Integer, nullable=False, default=2, server_default="2")
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    @classmethod
    def get(cls):
        settings = cls.query.order_by(cls.id).first()
        if settings is None:
            settings = cls(app_name="The Tai Chi Company", school_name="")
            db.session.add(settings)
            db.session.commit()
        return settings

    def serialize_public(self):
        return {
            "app_name": self.app_name,
            "school_name": self.school_name,
            "logo_url": self.logo_url,
            "primary_color": self.primary_color,
            "contact_phone": self.contact_phone,
            "contact_email": self.contact_email,
            "address": self.address,
            "copyright_line": self.copyright_line,
            "terms_of_service_text": self.terms_of_service_text,
            "article_categories": self.article_categories or [],
            "video_sections": self.video_sections or [],
            "teacher_name": self.teacher_name,
            "corner_name": self.corner_name,
            "corner_section": CORNER_SECTION,
            "corner_categories": self.corner_categories or [],
            "channel_banner_url": self.channel_banner_url,
            "channel_description": self.channel_description,
            "founding_member_end_date": self.founding_member_end_date.isoformat() if self.founding_member_end_date else None,
            "refund_days": self.refund_days if self.refund_days is not None else 7,
            # The Terms and Privacy pages only mention the watermark while it is switched on
            "video_watermark": bool(self.video_watermark),
        }

    def __repr__(self):
        return f"<SiteSettings {self.app_name}>"


class Tier(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(60), nullable=False)
    rank = db.Column(db.Integer, unique=True, nullable=False)
    description = db.Column(db.Text, nullable=True)
    sort_order = db.Column(db.Integer, nullable=False, default=0, server_default="0")

    plans = db.relationship("Plan", back_populates="tier", order_by="Plan.interval")

    def __repr__(self):
        return f"<Tier {self.name}>"

    def serialize(self, include_plans=True):
        data = {
            "id": self.id,
            "name": self.name,
            "rank": self.rank,
            "description": self.description,
            "sort_order": self.sort_order,
        }
        if include_plans:
            data["plans"] = [p.serialize() for p in self.plans if p.is_active]
        return data


class Plan(db.Model):
    """A PayPal billing plan. A price change means a new Plan row; old ones stay for existing subscribers."""
    id = db.Column(db.Integer, primary_key=True)
    tier_id = db.Column(db.Integer, db.ForeignKey("tier.id"), nullable=False)
    interval = db.Column(db.String(10), nullable=False)  # month / year
    price = db.Column(db.Numeric(10, 2), nullable=False)
    paypal_plan_id = db.Column(db.String(64), unique=True, nullable=True)  # live PayPal plan
    paypal_sandbox_plan_id = db.Column(db.String(64), unique=True, nullable=True)  # the same plan in PayPal sandbox
    is_active = db.Column(db.Boolean, nullable=False, default=True, server_default=db.true())  # offered to new subscribers
    is_founding = db.Column(db.Boolean, nullable=False, default=False, server_default=db.false())
    created_at = db.Column(db.DateTime, default=datetime.utcnow, server_default=db.func.now())

    tier = db.relationship("Tier", back_populates="plans")

    def __repr__(self):
        tier_name = self.tier.name if self.tier else "?"
        return f"<Plan {tier_name} {self.interval} ${self.price}>"

    @staticmethod
    def paypal_id_field():
        """Name of the plan ID column for the current PAYPAL_MODE."""
        from .paypal import is_live
        return "paypal_plan_id" if is_live() else "paypal_sandbox_plan_id"

    @property
    def paypal_id(self):
        return getattr(self, Plan.paypal_id_field())

    @paypal_id.setter
    def paypal_id(self, value):
        setattr(self, Plan.paypal_id_field(), value)

    @classmethod
    def by_paypal_id(cls, paypal_id):
        return cls.query.filter(getattr(cls, cls.paypal_id_field()) == paypal_id).first() if paypal_id else None

    def serialize(self):
        return {
            "id": self.id,
            "tier_id": self.tier_id,
            "tier_name": self.tier.name if self.tier else None,
            "tier_rank": self.tier.rank if self.tier else None,
            "interval": self.interval,
            "price": str(self.price),
            "paypal_plan_id": self.paypal_id,  # for the current PAYPAL_MODE
            "is_active": self.is_active,
            "is_founding": self.is_founding,
        }


class EncodingJob(db.Model):
    __tablename__ = "encoding_job"
    id = db.Column(db.Integer, primary_key=True)
    video_id = db.Column(db.Integer, db.ForeignKey("video.id"), nullable=False, index=True)
    status = db.Column(db.String(20), nullable=False, default="queued", server_default="queued")  # queued / running / done / failed
    attempts = db.Column(db.Integer, nullable=False, default=0, server_default="0")
    error = db.Column(db.Text, nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, server_default=db.func.now())
    started_at = db.Column(db.DateTime, nullable=True)
    finished_at = db.Column(db.DateTime, nullable=True)
    # When the admin was emailed that this job has waited over an hour without the worker starting it
    stall_alerted_at = db.Column(db.DateTime, nullable=True)

    video = db.relationship("Video")

    def __repr__(self):
        return f"<EncodingJob {self.id} video={self.video_id} {self.status}>"


def _uuid_str():
    return str(uuid.uuid4())


class PlaybackSession(db.Model):
    __tablename__ = "playback_session"
    id = db.Column(db.String(36), primary_key=True, default=_uuid_str)
    # Empty for a visitor without an account watching a free preview in the channel
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=True, index=True)
    video_id = db.Column(db.Integer, db.ForeignKey("video.id"), nullable=False)
    started_at = db.Column(db.DateTime, default=datetime.utcnow, server_default=db.func.now())
    last_heartbeat_at = db.Column(db.DateTime, default=datetime.utcnow)
    ip = db.Column(db.String(64), nullable=True)
    user_agent = db.Column(db.String(500), nullable=True)
    is_active = db.Column(db.Boolean, nullable=False, default=True, server_default=db.true())
    position_seconds = db.Column(db.Integer, nullable=True)  # last position reported by the player
    key_request_count = db.Column(db.Integer, nullable=False, default=0, server_default="0")
    last_key_at = db.Column(db.DateTime, nullable=True)
    segment_count = db.Column(db.Integer, nullable=False, default=0, server_default="0")  # reported by the Worker
    flagged = db.Column(db.Boolean, nullable=False, default=False, server_default=db.false())
    ended_at = db.Column(db.DateTime, nullable=True)
    end_reason = db.Column(db.String(40), nullable=True)  # stopped / timeout / replaced / access_lost
    # Download-speed check (api/playback_rules.py): pieces fetched in the current 10-minute window, seeks the
    # player reported in it, how many windows ran well above playback speed, and when the whole video was fetched
    window_started_at = db.Column(db.DateTime, nullable=True)
    window_pieces = db.Column(db.Integer, nullable=False, default=0, server_default="0")
    window_seeks = db.Column(db.Integer, nullable=False, default=0, server_default="0")
    fast_windows = db.Column(db.Integer, nullable=False, default=0, server_default="0")
    fetched_all_at = db.Column(db.DateTime, nullable=True)

    user = db.relationship("User")
    video = db.relationship("Video")

    def end(self, reason):
        if self.is_active:
            self.is_active = False
            self.ended_at = datetime.utcnow()
            self.end_reason = reason

    def device_label(self):
        """Plain description of the device, from the browser's user agent."""
        ua = self.user_agent or ""
        for needle, label in (("iPhone", "iPhone"), ("iPad", "iPad"), ("Android", "Android phone or tablet"),
                              ("CrKey", "Chromecast"), ("Windows", "Windows computer"),
                              ("Macintosh", "Mac computer"), ("Linux", "computer")):
            if needle in ua:
                return label
        return "another device"


class SecurityEvent(db.Model):
    __tablename__ = "security_event"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=True, index=True)
    type = db.Column(db.String(60), nullable=False)
    details = db.Column(db.JSON, nullable=True)
    is_reviewed = db.Column(db.Boolean, nullable=False, default=False, server_default=db.false())
    created_at = db.Column(db.DateTime, default=datetime.utcnow, server_default=db.func.now(), index=True)

    user = db.relationship("User")

    def __repr__(self):
        return f"<SecurityEvent {self.type} user={self.user_id}>"


class EmailLog(db.Model):
    """Every member email the app sends (shown in /admin > Emails). dedupe_key stops the same plan email going
    out twice when PayPal sends an event again."""
    __tablename__ = "email_log"
    id = db.Column(db.Integer, primary_key=True)
    kind = db.Column(db.String(40), nullable=False, index=True)
    to_email = db.Column(db.String(120), nullable=False)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id", ondelete="SET NULL"), nullable=True, index=True)
    video_id = db.Column(db.Integer, db.ForeignKey("video.id", ondelete="SET NULL"), nullable=True)
    subject = db.Column(db.String(300), nullable=True)
    status = db.Column(db.String(10), nullable=False, default="sending", server_default="sending")  # sending / sent / failed
    error = db.Column(db.String(500), nullable=True)
    is_test = db.Column(db.Boolean, nullable=False, default=False, server_default=db.false())
    dedupe_key = db.Column(db.String(200), nullable=True, unique=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, server_default=db.func.now(), index=True)

    user = db.relationship("User")
    video = db.relationship("Video")


class VideoAnnouncement(db.Model):
    """One "new video" email to members, sent a little at a time to stay under Gmail's daily limit."""
    __tablename__ = "video_announcement"
    id = db.Column(db.Integer, primary_key=True)
    video_id = db.Column(db.Integer, db.ForeignKey("video.id", ondelete="CASCADE"), nullable=False, unique=True)
    created_by = db.Column(db.Integer, db.ForeignKey("user.id", ondelete="SET NULL"), nullable=True)
    status = db.Column(db.String(10), nullable=False, default="sending", server_default="sending")  # sending / done
    total = db.Column(db.Integer, nullable=False, default=0, server_default="0")
    created_at = db.Column(db.DateTime, default=datetime.utcnow, server_default=db.func.now())
    finished_at = db.Column(db.DateTime, nullable=True)

    video = db.relationship("Video")
    starter = db.relationship("User", foreign_keys=[created_by])

    def counts(self):
        rows = db.session.query(AnnouncementRecipient.status, db.func.count(AnnouncementRecipient.id)) \
            .filter(AnnouncementRecipient.announcement_id == self.id).group_by(AnnouncementRecipient.status).all()
        counts = {"pending": 0, "sent": 0, "failed": 0, "skipped": 0}
        counts.update({status: n for status, n in rows})
        return counts


class AnnouncementRecipient(db.Model):
    __tablename__ = "announcement_recipient"
    __table_args__ = (db.UniqueConstraint("announcement_id", "user_id", name="uq_announcement_recipient"),
                      db.Index("ix_announcement_recipient_status", "announcement_id", "status"))
    id = db.Column(db.Integer, primary_key=True)
    announcement_id = db.Column(db.Integer, db.ForeignKey("video_announcement.id", ondelete="CASCADE"), nullable=False)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id", ondelete="CASCADE"), nullable=False)
    status = db.Column(db.String(10), nullable=False, default="pending", server_default="pending")  # pending/sent/failed/skipped
    sent_at = db.Column(db.DateTime, nullable=True)

    user = db.relationship("User")


class ContentDigest(db.Model):
    """One "New this week" email: the articles and videos that were new, sent to every member who has
    "Email me new content" on, a little at a time to stay under Gmail's daily limit.
    kind: "weekly" (the Render cron job) or "manual" ("Send digest now" in /admin > Emails)."""
    __tablename__ = "content_digest"
    id = db.Column(db.Integer, primary_key=True)
    kind = db.Column(db.String(10), nullable=False, default="weekly", server_default="weekly")
    created_by = db.Column(db.Integer, db.ForeignKey("user.id", ondelete="SET NULL"), nullable=True)
    article_ids = db.Column(db.JSON, nullable=False, default=list)
    video_ids = db.Column(db.JSON, nullable=False, default=list)
    status = db.Column(db.String(10), nullable=False, default="sending", server_default="sending")  # sending / done
    total = db.Column(db.Integer, nullable=False, default=0, server_default="0")
    created_at = db.Column(db.DateTime, default=datetime.utcnow, server_default=db.func.now())
    finished_at = db.Column(db.DateTime, nullable=True)

    starter = db.relationship("User", foreign_keys=[created_by])

    def counts(self):
        rows = db.session.query(DigestRecipient.status, db.func.count(DigestRecipient.id)) \
            .filter(DigestRecipient.digest_id == self.id).group_by(DigestRecipient.status).all()
        counts = {"pending": 0, "sent": 0, "failed": 0, "skipped": 0}
        counts.update({status: n for status, n in rows})
        return counts


class DigestRecipient(db.Model):
    __tablename__ = "digest_recipient"
    __table_args__ = (db.UniqueConstraint("digest_id", "user_id", name="uq_digest_recipient"),
                      db.Index("ix_digest_recipient_status", "digest_id", "status"))
    id = db.Column(db.Integer, primary_key=True)
    digest_id = db.Column(db.Integer, db.ForeignKey("content_digest.id", ondelete="CASCADE"), nullable=False)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id", ondelete="CASCADE"), nullable=False)
    status = db.Column(db.String(10), nullable=False, default="pending", server_default="pending")  # pending/sent/failed/skipped
    sent_at = db.Column(db.DateTime, nullable=True)

    user = db.relationship("User")


PROGRESS_BUCKET_SECONDS = 5


class VideoProgress(db.Model):
    """Where a member stopped in a video, so it starts there next time (and the red bar on its picture).
    Saved from the player's heartbeats. watched / percent_watched / completed_at are for the "Done" feature
    of the video player upgrade that is not shipped yet; this release only uses the position."""
    __tablename__ = "video_progress"
    __table_args__ = (db.UniqueConstraint("user_id", "video_id", name="uq_video_progress_user_video"),)
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id", ondelete="CASCADE"), nullable=False, index=True)
    video_id = db.Column(db.Integer, db.ForeignKey("video.id", ondelete="CASCADE"), nullable=False)
    position_seconds = db.Column(db.Integer, nullable=False, default=0, server_default="0")
    duration_seconds = db.Column(db.Integer, nullable=True)
    watched = db.Column(db.Text, nullable=True)
    percent_watched = db.Column(db.Integer, nullable=False, default=0, server_default="0")
    completed_at = db.Column(db.DateTime, nullable=True)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, index=True)

    video = db.relationship("Video")


class VideoView(db.Model):
    """One row per member and video: a video's view count goes up once per member, the first time they play it."""
    __tablename__ = "video_view"
    __table_args__ = (db.UniqueConstraint("user_id", "video_id", name="uq_video_view_user_video"),)
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id", ondelete="CASCADE"), nullable=False)
    video_id = db.Column(db.Integer, db.ForeignKey("video.id", ondelete="CASCADE"), nullable=False, index=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, server_default=db.func.now())


class WebhookEvent(db.Model):
    """PayPal webhook event IDs, so each event is processed only once."""
    __tablename__ = "webhook_event"
    id = db.Column(db.Integer, primary_key=True)
    event_id = db.Column(db.String(100), unique=True, nullable=False)
    event_type = db.Column(db.String(100), nullable=True)
    payload = db.Column(db.JSON, nullable=True)
    received_at = db.Column(db.DateTime, default=datetime.utcnow, server_default=db.func.now())
    processed_at = db.Column(db.DateTime, nullable=True)

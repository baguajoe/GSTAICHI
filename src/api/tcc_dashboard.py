"""Numbers for the admin dashboard (/admin). Read-only."""
from collections import Counter
from datetime import datetime, timedelta
from decimal import Decimal
from sqlalchemy import func
from .models import db, User, Tier, Video, Article, PlaybackSession, EncodingJob, Question, SecurityEvent
from .playback_rules import flagged_accounts
from .encoding_watch import stalled_summary

TOP = 10


def _month_start(now):
    return now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)


def subscribers_by_tier():
    """Paying members (not teachers/admins) by tier, plus members with access granted by an admin."""
    tiers = Tier.query.order_by(Tier.rank).all()
    paid, granted = Counter(), Counter()
    revenue = Decimal("0")
    members = (User.query.filter(User.role == "member")
               .filter((User.tier_rank >= 1) | (User.granted_tier_rank >= 1)).all())
    for user in members:
        if user.tier_rank >= 1 and user.has_active_access:
            paid[user.tier_rank] += 1
            # cancelled members still have access but will not pay again
            if user.subscription_status in ("active", "past_due") and user.current_plan:
                price = Decimal(str(user.current_plan.price))
                revenue += price if user.current_plan.interval == "month" else price / 12
        elif user.granted_rank >= 1:
            granted[user.granted_rank] += 1
    rows = [{"tier": t.name, "paid": paid[t.rank], "granted": granted[t.rank]} for t in tiers]
    return rows, sum(paid.values()), sum(granted.values()), revenue.quantize(Decimal("0.01"))


def most_watched(since):
    rows = (db.session.query(PlaybackSession.video_id, func.count(PlaybackSession.id),
                             func.count(func.distinct(PlaybackSession.user_id)))
            .filter(PlaybackSession.started_at >= since)
            .group_by(PlaybackSession.video_id)
            .order_by(func.count(PlaybackSession.id).desc()).limit(TOP).all())
    videos = {v.id: v for v in Video.query.filter(Video.id.in_([r[0] for r in rows])).all()} if rows else {}
    return [{"title": videos[r[0]].title if r[0] in videos else "(deleted)", "plays": r[1], "members": r[2]}
            for r in rows]


NO_SOURCE = "(no ref)"


def _count_by_source(query):
    return Counter({source or NO_SOURCE: n for source, n in
                    query.with_entities(User.signup_source, func.count(User.id)).group_by(User.signup_source).all()})


def signups_by_source(now=None):
    """Where members came from (the ?ref= on their first link, e.g. youtube): new accounts and members who
    started paying, in the last 30 days and all time. Most signups first."""
    since = (now or datetime.utcnow()) - timedelta(days=30)
    members = User.query.filter(User.role == "member")
    paid = members.filter(User.subscribed_at.isnot(None))
    counts = {
        "signups_30d": _count_by_source(members.filter(User.created_at >= since)),
        "signups_all": _count_by_source(members),
        "paid_30d": _count_by_source(paid.filter(User.subscribed_at >= since)),
        "paid_all": _count_by_source(paid),
    }
    sources = set().union(*counts.values())
    rows = [{"source": s, **{k: c[s] for k, c in counts.items()}} for s in sources]
    rows.sort(key=lambda r: (r["source"] == NO_SOURCE, -r["signups_all"], -r["paid_all"], r["source"]))
    return rows


def dashboard_stats(now=None):
    now = now or datetime.utcnow()
    month = _month_start(now)
    tiers, paid_total, granted_total, revenue = subscribers_by_tier()
    failed_videos = Video.query.filter_by(status="failed").order_by(Video.updated_at.desc()).all()
    open_questions = Question.query.filter_by(status="new").order_by(Question.created_at).all()
    return {
        "month_name": now.strftime("%B %Y"),
        "tiers": tiers,
        "paid_total": paid_total,
        "granted_total": granted_total,
        "monthly_revenue": revenue,
        "free_total": sum(1 for u in User.query.filter(User.role == "member", User.is_suspended.is_(False)).all()
                          if not u.is_paying_member),
        "signups": User.query.filter(User.role == "member", User.created_at >= month).count(),
        "new_subscribers": User.query.filter(User.role == "member", User.subscribed_at >= month).count(),
        "cancellations": User.query.filter(User.role == "member", User.cancelled_at >= month).count(),
        "most_watched": most_watched(now - timedelta(days=30)),
        "sources": signups_by_source(now),
        "most_read": [{"title": a.title, "reads": a.read_count or 0} for a in
                      Article.query.filter(Article.members_only.is_(True), Article.read_count > 0)
                      .order_by(Article.read_count.desc()).limit(TOP).all()],
        "open_questions": len(open_questions),
        "oldest_questions": [{"asked": q.created_at, "member": (q.user.name or q.user.email) if q.user else "",
                              "subject": q.subject, "text": q.question[:160]}
                             for q in open_questions[:5]],
        "stalled_videos": stalled_summary(now),
        "failed_videos": [{"id": v.id, "title": v.title, "reason": v.failure_reason} for v in failed_videos],
        "failed_jobs_30d": EncodingJob.query.filter(EncodingJob.status == "failed",
                                                    EncodingJob.created_at >= now - timedelta(days=30)).count(),
        "waiting_jobs": EncodingJob.query.filter(EncodingJob.status.in_(("queued", "running"))).count(),
        "flagged": flagged_accounts(),
        "suspended": User.query.filter_by(is_suspended=True).count(),
    }

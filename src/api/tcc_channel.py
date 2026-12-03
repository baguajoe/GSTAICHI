"""Vincent's Channel: the teacher's videos as a YouTube-style channel (/api/tcc/channel).

Paid members (any level) watch everything; free accounts and visitors watch the videos marked "Free preview"
and see the others locked (title, picture and description only; /play refuses them, so they never get a
playable address). The section key is still "vincents-corner" from when it was called Vincent's Corner.
"""
from datetime import datetime, timedelta
from flask import jsonify, request
from sqlalchemy import func, or_
from .models import Video, VideoProgress, SiteSettings, CORNER_SECTION, CHANNEL_NEW_DAYS
from .extensions import limiter
from .rich_text import reader_html, DESCRIPTION_BLOCKS
from .taichi_company import tcc, library_videos, _card, _viewer
from .tcc_playback import RESUME_END_MARGIN

PAGE_SIZE = 24
MAX_PAGE_SIZE = 48
UP_NEXT_LIMIT = 12
MAX_SEARCH_LENGTH = 100
SORTS = ("newest", "oldest", "views")


def channel_videos():
    """Channel videos members can see now, without the ones still waiting for their video file."""
    return (library_videos().filter(Video.section == CORNER_SECTION)
            .filter(Video.status == "ready", Video.hls_master_path.isnot(None)))


def _date_column():
    return func.coalesce(Video.publish_at, Video.created_at)


def _sorted(query, sort):
    query = query.order_by(None)  # drop the library's own order (sort_order) first
    date = _date_column()
    if sort == "oldest":
        return query.order_by(date.asc(), Video.id.asc())
    if sort == "views":
        return query.order_by(func.coalesce(Video.views, 0).desc(), date.desc(), Video.id.desc())
    return query.order_by(date.desc(), Video.id.desc())


def _search(query, text):
    words = [w for w in (text or "").strip()[:MAX_SEARCH_LENGTH].split() if w]
    for word in words:
        pattern = "%" + word.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        query = query.filter(or_(Video.title.ilike(pattern, escape="\\"),
                                 Video.short_description.ilike(pattern, escape="\\"),
                                 Video.long_description.ilike(pattern, escape="\\")))
    return query


def _progress_for(viewer, videos):
    if viewer is None or not videos:
        return {}
    rows = VideoProgress.query.filter(VideoProgress.user_id == viewer.id,
                                      VideoProgress.video_id.in_([v.id for v in videos])).all()
    return {p.video_id: p for p in rows}


def watched_percent(progress, video):
    """How much of the red bar to fill on the picture: where the member stopped, as a share of the video."""
    if progress is None or not progress.position_seconds:
        return 0
    duration = video.duration_seconds or progress.duration_seconds
    if not duration:
        return 0
    if progress.position_seconds >= duration - RESUME_END_MARGIN:
        return 100
    return max(1, min(100, round(progress.position_seconds * 100 / duration)))


def channel_card(video, viewer, progress=None, now=None):
    now = now or datetime.utcnow()
    data = _card(video, viewer)
    date = video.publish_at or video.created_at
    data["date"] = date.isoformat() if date else None
    data["is_new"] = bool(date and now - date < timedelta(days=CHANNEL_NEW_DAYS))
    data["is_free_preview"] = video.is_channel_preview
    data["watched_percent"] = watched_percent(progress, video) if viewer else 0
    return data


def _int_arg(name, default, low, high):
    try:
        return max(low, min(high, int(request.args.get(name, default))))
    except (TypeError, ValueError):
        return default


def _channel_info():
    settings = SiteSettings.get()
    return {
        "name": settings.corner_name or "Vincent's Channel",
        "description": settings.channel_description or "",
        "banner_url": settings.channel_banner_url or None,
        "categories": settings.corner_categories or [],
        "video_count": channel_videos().count(),
    }


@tcc.route('/channel', methods=['GET'])
@limiter.limit("60 per minute")
def get_channel():
    """One page of channel videos. ?category= ?q= (title and description) ?sort=newest|oldest|views
    ?offset= ?limit= (the page asks for the next ones with "Show more")."""
    viewer = _viewer()
    sort = request.args.get("sort") if request.args.get("sort") in SORTS else "newest"
    offset = _int_arg("offset", 0, 0, 100000)
    limit = _int_arg("limit", PAGE_SIZE, 1, MAX_PAGE_SIZE)
    query = channel_videos()
    category = (request.args.get("category") or "").strip()
    if category and category.lower() != "all":
        query = query.filter(Video.category == category)
    query = _search(query, request.args.get("q"))
    total = query.count()
    videos = _sorted(query, sort).offset(offset).limit(limit).all()
    progress = _progress_for(viewer, videos)
    now = datetime.utcnow()
    return jsonify({
        "channel": _channel_info(),
        "videos": [channel_card(v, viewer, progress.get(v.id), now) for v in videos],
        "total": total,
        "offset": offset,
        "has_more": offset + len(videos) < total,
        "sort": sort,
    })


@tcc.route('/channel/<slug>', methods=['GET'])
@limiter.limit("60 per minute")
def get_channel_video(slug):
    """A channel video's page: the video (playable through /play only if the viewer may watch it) and Up next,
    other channel videos with the same category first."""
    viewer = _viewer()
    video = channel_videos().filter(Video.slug == slug).first()
    if video is None:
        return jsonify({"msg": "We could not find that video."}), 404
    others = _sorted(channel_videos().filter(Video.id != video.id), "newest").all()
    same = [v for v in others if video.category and v.category == video.category]
    up_next = (same + [v for v in others if v not in same])[:UP_NEXT_LIMIT]
    progress = _progress_for(viewer, [video] + up_next)
    now = datetime.utcnow()
    data = channel_card(video, viewer, progress.get(video.id), now)
    data["long_description_html"] = reader_html(video.long_description, f"video-{video.id}", DESCRIPTION_BLOCKS)
    data["chapters"] = video.chapters or []
    data["channel"] = _channel_info()
    data["up_next"] = [channel_card(v, viewer, progress.get(v.id), now) for v in up_next]
    return jsonify(data)

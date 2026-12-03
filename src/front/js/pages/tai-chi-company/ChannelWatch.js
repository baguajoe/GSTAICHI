import React, { useEffect, useState } from "react";
import { Link, useLocation, useNavigate, useParams } from "react-router-dom";
import { useTcc } from "../../component/tai-chi-company/TccContext";
import { apiFetch } from "../../component/tai-chi-company/api";
import ProtectedPlayer from "../../component/tai-chi-company/ProtectedPlayer";
import { ArticleContent } from "../../component/tai-chi-company/ArticleView";
import { PracticeNote } from "../../component/tai-chi-company/legal";
import { usePageMeta } from "../../component/tai-chi-company/pageMeta";
import {
    ChannelThumb, ChannelMeta, channelUrl, formatDate, viewsLabel
} from "../../component/tai-chi-company/channelCards";

// One video in Vincent's Channel: /tai-chi-company/channel/<slug> (the link Vincent shares, e.g. under a
// YouTube clip with ?ref=youtube). A big player, then the title, date, views and description, with Up next
// beside it (below on phones). At the end, the next video starts after a 5-second countdown.

const COUNTDOWN_SECONDS = 5;

// Free accounts and visitors on a members-only video: the picture with a lock, and the way to join.
// They never get a playable address: the server refuses /play for them.
const LockedVideo = ({ video }) => (
    <div className="tcc-ch-locked">
        <ChannelThumb video={{ ...video, watched_percent: 0, is_free_preview: false }} />
        <div className="tcc-ch-locked-panel">
            <p className="tcc-player-title"><i className="fas fa-lock" aria-hidden="true"></i> For paid members</p>
            <p>This video is part of every paid plan.</p>
            <Link to="/tai-chi-company/join" className="custom-btn1 tcc-btn tcc-btn-big">Join to watch the full video</Link>
        </div>
    </div>
);

const Countdown = ({ next, onCancel, onGo }) => {
    const [left, setLeft] = useState(COUNTDOWN_SECONDS);
    useEffect(() => {
        if (left <= 0) {
            onGo();
            return undefined;
        }
        const timer = setTimeout(() => setLeft(l => l - 1), 1000);
        return () => clearTimeout(timer);
    }, [left]); // eslint-disable-line react-hooks/exhaustive-deps
    return (
        <div className="tcc-ch-countdown" role="status" aria-live="polite">
            <p>Up next in <strong>{left}</strong></p>
            <p className="tcc-ch-countdown-title">{next.title}</p>
            <div className="tcc-button-row">
                <button type="button" className="custom-btn1 tcc-btn" onClick={onGo}>Play now</button>
                <button type="button" className="tcc-btn tcc-btn-outline" onClick={onCancel}>Cancel</button>
            </div>
        </div>
    );
};

const Description = ({ video }) => {
    const [open, setOpen] = useState(false);
    const hasLong = !!video.long_description_html;
    if (!video.short_description && !hasLong) return null;
    return (
        <div className="tcc-ch-description-box">
            <p className="tcc-ch-watch-meta">
                {viewsLabel(video.views)} · {formatDate(video.date)}
                {video.category && <> · {video.category}</>}
                {video.is_free_preview && <> · <span className="tcc-ch-free-inline">Free preview</span></>}
            </p>
            {video.short_description && <p>{video.short_description}</p>}
            {hasLong && open && <ArticleContent html={video.long_description_html} />}
            {hasLong && (
                <button type="button" className="tcc-link-button" aria-expanded={open} onClick={() => setOpen(o => !o)}>
                    {open ? "Show less" : "Show more"}
                </button>
            )}
        </div>
    );
};

const UpNext = ({ videos }) => (
    <aside className="tcc-ch-up-next" aria-label="Up next">
        <h2>Up next</h2>
        {videos.length === 0 ? <p>More videos are coming soon.</p> : (
            <ul>
                {videos.map(v => (
                    <li key={v.id}>
                        <Link to={channelUrl(v.slug)} className="tcc-ch-next-item">
                            <ChannelThumb video={v} small />
                            <div>
                                <span className="tcc-ch-title">{v.title}</span>
                                <ChannelMeta video={v} />
                            </div>
                        </Link>
                    </li>
                ))}
            </ul>
        )}
    </aside>
);

const ShareLink = ({ slug }) => {
    const [copied, setCopied] = useState(false);
    const url = `${window.location.origin}${channelUrl(slug)}`;
    const copy = async () => {
        try {
            await navigator.clipboard.writeText(url);
            setCopied(true);
            setTimeout(() => setCopied(false), 3000);
        } catch (e) {
            window.prompt("Copy this link:", url);
        }
    };
    return (
        <button type="button" className="tcc-btn tcc-btn-outline" onClick={copy}>
            <i className="fas fa-link" aria-hidden="true"></i> {copied ? "Link copied" : "Copy link"}
        </button>
    );
};

const ChannelWatch = () => {
    const { slug } = useParams();
    const navigate = useNavigate();
    const { settings, user, userLoaded } = useTcc();
    const [video, setVideo] = useState(null);
    const [error, setError] = useState(null);
    const [ended, setEnded] = useState(false);
    const { state } = useLocation();
    const startNow = !!(state && state.autoplay); // opened by the countdown at the end of the last video

    useEffect(() => {
        if (!userLoaded) return;
        setVideo(null);
        setError(null);
        setEnded(false);
        apiFetch(`/api/tcc/channel/${encodeURIComponent(slug)}`)
            .then(setVideo)
            .catch(e => setError(e.message));
        window.scrollTo(0, 0);
    }, [slug, userLoaded, user && user.id]);

    const channelName = settings.corner_name || "Vincent's Channel";
    usePageMeta(video ? {
        title: `${video.title} · ${channelName}`,
        description: video.short_description || undefined,
        url: `${window.location.origin}${channelUrl(video.slug)}`,
        image: video.thumbnail_url || undefined,
        indexable: true
    } : null);

    if (error) {
        return (
            <div className="tcc-page tcc-center">
                <p className="tcc-error" role="alert">{error}</p>
                <Link to="/tai-chi-company/channel" className="custom-btn1 tcc-btn">Back to {channelName}</Link>
            </div>
        );
    }
    if (!video) return <p className="tcc-page tcc-center">Loading…</p>;

    const next = video.up_next.find(v => !v.locked);
    const goNext = () => navigate(channelUrl(next.slug), { state: { autoplay: true } });

    return (
        <div className="tcc-page tcc-ch-watch">
            <p><Link to="/tai-chi-company/channel" className="tcc-text-link">&larr; {channelName}</Link></p>
            <div className="tcc-ch-watch-layout">
                <div className="tcc-ch-watch-main">
                    <div className="tcc-ch-player">
                        {video.locked
                            ? <LockedVideo video={video} />
                            : <ProtectedPlayer key={video.slug} video={video} autoStart={startNow}
                                onEnded={() => setEnded(true)} />}
                        {ended && next && (
                            <Countdown key={next.slug} next={next} onGo={goNext} onCancel={() => setEnded(false)} />
                        )}
                    </div>
                    <PracticeNote />
                    <h1 className="tcc-watch-title">{video.title}</h1>
                    <div className="tcc-button-row tcc-left">
                        <ShareLink slug={video.slug} />
                    </div>
                    <Description video={video} />
                </div>
                <UpNext videos={video.up_next} />
            </div>
        </div>
    );
};

export default ChannelWatch;

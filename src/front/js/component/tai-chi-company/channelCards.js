import React, { useState } from "react";
import { Link } from "react-router-dom";

// Vincent's Channel: the video cards (picture, length, title, category, date, views) and their small helpers.

export const channelUrl = (slug) => `/tai-chi-company/channel/${slug}`;

const asDate = (iso) => (iso ? new Date(iso.endsWith("Z") ? iso : `${iso}Z`) : null);

// "3 days ago", like YouTube
export const timeAgo = (iso) => {
    const date = asDate(iso);
    if (!date) return "";
    const seconds = Math.max(0, (Date.now() - date.getTime()) / 1000);
    const steps = [[60 * 60 * 24 * 365, "year"], [60 * 60 * 24 * 30, "month"], [60 * 60 * 24 * 7, "week"],
        [60 * 60 * 24, "day"], [60 * 60, "hour"], [60, "minute"]];
    for (const [size, unit] of steps) {
        const n = Math.floor(seconds / size);
        if (n >= 1) return `${n} ${unit}${n > 1 ? "s" : ""} ago`;
    }
    return "Just now";
};

export const formatDate = (iso) => {
    const date = asDate(iso);
    return date ? date.toLocaleDateString(undefined, { year: "numeric", month: "long", day: "numeric" }) : "";
};

export const viewsLabel = (n) => `${(n || 0).toLocaleString()} view${n === 1 ? "" : "s"}`;

// 12:05 or 1:02:30 for the badge on the picture
export const clock = (seconds) => {
    if (!seconds) return null;
    const s = Math.round(seconds);
    const h = Math.floor(s / 3600);
    const m = Math.floor((s % 3600) / 60);
    const sec = String(s % 60).padStart(2, "0");
    return h ? `${h}:${String(m).padStart(2, "0")}:${sec}` : `${m}:${sec}`;
};

export const ChannelThumb = ({ video, small = false }) => {
    const [broken, setBroken] = useState(false);
    const length = clock(video.duration_seconds);
    return (
        <div className={`tcc-ch-thumb${small ? " tcc-ch-thumb-small" : ""}`}>
            {video.thumbnail_url && !broken
                ? <img src={video.thumbnail_url} alt="" loading="lazy" onError={() => setBroken(true)} />
                : <div className="tcc-ch-thumb-empty" aria-hidden="true"><i className="fas fa-play" /></div>}
            {video.locked && (
                <span className="tcc-ch-lock" title="For paid members">
                    <i className="fas fa-lock" aria-hidden="true"></i><span className="tcc-visually-hidden"> For paid members</span>
                </span>
            )}
            {video.is_free_preview && <span className="tcc-ch-free">Free preview</span>}
            {length && <span className="tcc-ch-length">{length}</span>}
            {video.watched_percent > 0 && (
                <span className="tcc-ch-watched" aria-hidden="true"><span style={{ width: `${video.watched_percent}%` }} /></span>
            )}
        </div>
    );
};

// Two short lines, like YouTube: the category, then "37 views · 3 days ago" and the New badge
export const ChannelMeta = ({ video }) => (
    <div className="tcc-ch-meta">
        {video.category && <p>{video.category}</p>}
        <p>
            {viewsLabel(video.views)}{video.date && <> &middot; {timeAgo(video.date)}</>}
            {video.is_new && <span className="tcc-ch-new">New</span>}
        </p>
    </div>
);

export const ChannelCard = ({ video }) => (
    <Link to={channelUrl(video.slug)} className="tcc-ch-card">
        <ChannelThumb video={video} />
        <h3 className="tcc-ch-title">{video.title}</h3>
        <ChannelMeta video={video} />
    </Link>
);

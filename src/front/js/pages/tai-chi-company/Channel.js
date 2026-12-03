import React, { useEffect, useRef, useState } from "react";
import { Link, Navigate, useLocation, useSearchParams } from "react-router-dom";
import { useTcc } from "../../component/tai-chi-company/TccContext";
import { apiFetch } from "../../component/tai-chi-company/api";
import { ChannelCard } from "../../component/tai-chi-company/channelCards";
import vincentPhoto from "../../../img/VincentHoldBall.jpg";

// Vincent's Channel: all of Vincent's videos (Prague workshops, explanations, demonstrations, tips), like a
// YouTube channel. Paid members watch everything; other visitors see the free previews and locked cards.
// The tab, search and sort are kept in the address (?category=&q=&sort=) so Back returns to the same list.

const PAGE_SIZE = 24;
const SORTS = [{ key: "newest", label: "Newest" }, { key: "oldest", label: "Oldest" }, { key: "views", label: "Most viewed" }];

export const ChannelBanner = ({ channel }) => {
    const { settings } = useTcc();
    const name = channel.name || settings.corner_name || "Vincent's Channel";
    const count = channel.video_count;
    return (
        <section className="tcc-ch-banner" aria-label={name}>
            <div className="tcc-ch-banner-art"
                style={channel.banner_url ? { backgroundImage: `url("${channel.banner_url.replace(/"/g, "%22")}")` } : undefined} />
            <div className="tcc-ch-banner-info">
                <img src={vincentPhoto} alt={settings.teacher_name || "Vincent"} className="tcc-ch-avatar" />
                <div>
                    <h1 className="tcc-ch-name">{name}</h1>
                    {channel.description && <p className="tcc-ch-description">{channel.description}</p>}
                    {typeof count === "number" && <p className="tcc-ch-count">{count} video{count === 1 ? "" : "s"}</p>}
                </div>
            </div>
        </section>
    );
};

const Channel = () => {
    const { settings, user, userLoaded } = useTcc();
    const [params, setParams] = useSearchParams();
    const category = params.get("category") || "all";
    const sort = SORTS.some(s => s.key === params.get("sort")) ? params.get("sort") : "newest";
    const query = params.get("q") || "";
    const [search, setSearch] = useState(query);
    const [data, setData] = useState(null); // { channel, videos, total, has_more }
    const [error, setError] = useState(null);
    const [loadingMore, setLoadingMore] = useState(false);
    const moreRef = useRef(null);
    const request = useRef(0);

    const listUrl = (offset) => {
        const q = new URLSearchParams({ sort, offset: String(offset), limit: String(PAGE_SIZE) });
        if (category !== "all") q.set("category", category);
        if (query) q.set("q", query);
        return `/api/tcc/channel?${q.toString()}`;
    };

    useEffect(() => {
        if (!userLoaded) return;
        const mine = ++request.current;
        setError(null);
        setData(d => (d ? { ...d, videos: null } : null));
        apiFetch(listUrl(0))
            .then(result => { if (mine === request.current) setData(result); })
            .catch(e => { if (mine === request.current) setError(e.message); });
    }, [userLoaded, user && user.id, category, sort, query]); // eslint-disable-line react-hooks/exhaustive-deps

    useEffect(() => setSearch(query), [query]);

    const loadMore = () => {
        if (!data || !data.has_more || loadingMore) return;
        const mine = request.current;
        setLoadingMore(true);
        apiFetch(listUrl(data.videos.length))
            .then(result => {
                if (mine !== request.current) return;
                setData(d => ({ ...result, videos: [...d.videos, ...result.videos.filter(v => !d.videos.some(o => o.id === v.id))] }));
            })
            .catch(e => setError(e.message))
            .finally(() => setLoadingMore(false));
    };

    // Load the next videos when the "Show more" button scrolls into view (the button still works by itself)
    useEffect(() => {
        const el = moreRef.current;
        if (!el || typeof IntersectionObserver === "undefined") return undefined;
        const observer = new IntersectionObserver((entries) => {
            if (entries.some(e => e.isIntersecting)) loadMore();
        }, { rootMargin: "400px" });
        observer.observe(el);
        return () => observer.disconnect();
    });

    const change = (key, value, fallback) => {
        const next = new URLSearchParams(params);
        if (!value || value === fallback) next.delete(key);
        else next.set(key, value);
        setParams(next, { replace: true });
    };

    const submitSearch = (e) => {
        e.preventDefault();
        change("q", search.trim(), "");
    };

    const categories = [{ key: "all", label: "All" }, ...(settings.corner_categories || []).map(c => ({ key: c, label: c }))];
    const channel = data ? data.channel : { name: settings.corner_name, description: settings.channel_description,
        banner_url: settings.channel_banner_url };
    const videos = data && data.videos;
    const showsPaidNote = userLoaded && !(user && user.is_paying_member);

    return (
        <div className="tcc-page tcc-ch-page">
            <ChannelBanner channel={channel} />

            {showsPaidNote && (
                <p className="tcc-notice tcc-ch-join-note">
                    The channel is included with every paid plan. Videos marked <strong>Free preview</strong> are free to watch.{" "}
                    <Link to="/tai-chi-company/join" className="tcc-text-link">See the plans</Link>
                </p>
            )}

            <div className="tcc-ch-toolbar">
                <div className="tcc-tabs tcc-ch-tabs" role="group" aria-label="Show videos by category">
                    {categories.map(c => (
                        <button key={c.key} type="button" aria-pressed={category === c.key}
                            className={`tcc-tab${category === c.key ? " active" : ""}`}
                            onClick={() => change("category", c.key, "all")}>
                            {c.label}
                        </button>
                    ))}
                </div>
                <div className="tcc-ch-tools">
                    <form className="tcc-ch-search" role="search" onSubmit={submitSearch}>
                        <label htmlFor="ch-search" className="tcc-visually-hidden">Search the channel</label>
                        <input id="ch-search" type="search" className="tcc-input" placeholder="Search videos"
                            value={search} onChange={(e) => setSearch(e.target.value)} />
                        <button type="submit" className="tcc-btn tcc-btn-outline">Search</button>
                    </form>
                    <label className="tcc-ch-sort">
                        <span>Sort by</span>
                        <select className="tcc-input" value={sort} onChange={(e) => change("sort", e.target.value, "newest")}>
                            {SORTS.map(s => <option key={s.key} value={s.key}>{s.label}</option>)}
                        </select>
                    </label>
                </div>
            </div>

            {error && <p className="tcc-error" role="alert">{error}</p>}
            {!videos && !error && <p>Loading…</p>}
            {videos && videos.length === 0 && (
                <p className="tcc-notice">
                    {query ? `No videos match "${query}".`
                        : category !== "all" ? "There are no videos in this category yet."
                            : `${settings.teacher_name || "Vincent"}'s first videos are coming soon.`}
                    {(query || category !== "all") && (
                        <> <button type="button" className="tcc-text-link tcc-link-button"
                            onClick={() => setParams(new URLSearchParams(), { replace: true })}>Show all videos</button></>
                    )}
                </p>
            )}
            {videos && videos.length > 0 && (
                <>
                    {query && <p className="tcc-ch-results">{data.total} video{data.total === 1 ? "" : "s"} found for "{query}"</p>}
                    <div className="tcc-ch-grid">
                        {videos.map(v => <ChannelCard key={v.id} video={v} />)}
                    </div>
                    {data.has_more && (
                        <div className="tcc-center tcc-section" ref={moreRef}>
                            <button type="button" className="tcc-btn tcc-btn-outline tcc-btn-big" onClick={loadMore} disabled={loadingMore}>
                                {loadingMore ? "Loading…" : "Show more"}
                            </button>
                        </div>
                    )}
                </>
            )}

            <section className="tcc-section tcc-ask">
                <h2>Ask {settings.teacher_name}</h2>
                <p>Have a question about your practice? Send it to {settings.teacher_name}. Some answers become videos here.</p>
                <Link to="/tai-chi-company/ask-vincent" className="custom-btn1 tcc-btn">Ask {settings.teacher_name} a question</Link>
            </section>
        </div>
    );
};

// The old address (/tai-chi-company/vincents-corner), keeping ?ref= and the rest of the query
export const CornerRedirect = () => {
    const { search } = useLocation();
    return <Navigate to={`/tai-chi-company/channel${search}`} replace />;
};

export default Channel;

import React from "react";
import { NavLink, Outlet, Link } from "react-router-dom";
import { TccProvider, useTcc, HELP_EMAIL } from "./TccContext";
import { useHomeScreenApp, useInstallPrompt } from "./homeScreenApp";
import { InstallButton, MacInstalledNotice } from "./InstallApp";
import HealthAgreement from "./HealthAgreement";
import { LegalLinks } from "./legal";
import { useRememberRef } from "./ref";
import "../../../styles/taiChiCompany.css";

const navItems = (settings, user) => [
    { to: "/tai-chi-company", label: "Home", end: true },
    { to: "/tai-chi-company/about", label: "About" },
    { to: "/tai-chi-company/library", label: "Library" },
    { to: "/tai-chi-company/channel", label: settings.corner_name || "Vincent's Channel" },
    { to: "/tai-chi-company/articles", label: "Articles" },
    { to: "/tai-chi-company/ask-vincent", label: `Ask ${settings.teacher_name || "Vincent"}` },
    { to: "/tai-chi-company/account", label: "Account" },
    ...(user && (user.role === "teacher" || user.role === "admin")
        ? [{ to: "/tai-chi-company/studio", label: "Studio" }]
        : [])
];

const navClass = ({ isActive }) => `tcc-nav-link${isActive ? " active" : ""}`;

const TccNav = () => {
    const { settings, user, userLoaded } = useTcc();
    return (
        <header className="tcc-header">
            <Link to="/tai-chi-company" className="tcc-brand">
                {settings.logo_url && <img src={settings.logo_url} alt="" className="tcc-brand-logo" />}
                <span>{settings.app_name}</span>
            </Link>
            <nav className="tcc-nav" aria-label={`${settings.app_name} menu`}>
                {navItems(settings, user).map(item => (
                    <NavLink key={item.to} to={item.to} end={item.end} className={navClass}>
                        {item.label}
                    </NavLink>
                ))}
                {userLoaded && !user && (
                    <>
                        <NavLink to="/tai-chi-company/login" className={navClass}>Log In</NavLink>
                        <NavLink to="/tai-chi-company/join" className={({ isActive }) => `tcc-nav-link tcc-nav-signup${isActive ? " active" : ""}`}>
                            Sign Up
                        </NavLink>
                    </>
                )}
                <InstallButton variant="nav" />
            </nav>
        </header>
    );
};

const TccFooter = () => {
    const { settings } = useTcc();
    const { installed } = useInstallPrompt();
    return (
        <footer className="tcc-footer">
            <p className="tcc-help-line">
                Need help? Email Vincent at <a href={`mailto:${HELP_EMAIL}`}>{HELP_EMAIL}</a>
            </p>
            <p className="tcc-copyright">
                &copy; {new Date().getFullYear()} {settings.copyright_line || settings.school_name}
            </p>
            <LegalLinks className="tcc-footer-links" />
            {!installed && (
                <p className="tcc-footer-links">
                    <Link to="/tai-chi-company/add-to-phone">Install the app on your phone or computer</Link>
                </p>
            )}
        </footer>
    );
};

const TccShell = () => {
    const { settings, loadError, loadSite } = useTcc();
    useHomeScreenApp(settings);
    useRememberRef();

    if (loadError) {
        return (
            <div className="tcc-app">
                <div className="tcc-page tcc-center">
                    <p className="tcc-error" role="alert">{loadError}</p>
                    <button type="button" className="custom-btn1 tcc-btn" onClick={loadSite}>Try again</button>
                </div>
            </div>
        );
    }
    if (!settings) {
        return <div className="tcc-app"><p className="tcc-page tcc-center">Loading…</p></div>;
    }

    return (
        <div className="tcc-app" style={{ "--primary-color": settings.primary_color }}>
            <TccNav />
            <main className="tcc-main">
                <Outlet />
            </main>
            <TccFooter />
            <MacInstalledNotice />
            <HealthAgreement />
        </div>
    );
};

const TccLayout = () => (
    <TccProvider>
        <TccShell />
    </TccProvider>
);

export default TccLayout;

import os
import secrets
from datetime import datetime
from flask import request, redirect, url_for, session, render_template_string, abort, flash, current_app
from flask_admin import Admin, AdminIndexView, expose, BaseView, helpers as admin_helpers, babel as admin_babel
from flask_admin.actions import action
from flask_admin.contrib.sqla import ModelView
from flask_admin.form import SecureForm
from markupsafe import Markup
from werkzeug.security import check_password_hash, generate_password_hash
from itsdangerous import URLSafeTimedSerializer, BadSignature, SignatureExpired
from wtforms import SelectField
from wtforms.validators import NumberRange, ValidationError
from sqlalchemy import func
from .models import (db, User, Class, Book, Video, Article, SiteSettings, Tier, Plan, Question,
                     EncodingJob, PlaybackSession, SecurityEvent, WebhookEvent, CORNER_SECTION)
from .extensions import limiter
from .security import EVENT_LABELS, suspend_user, unsuspend_user
from .tcc_dashboard import dashboard_stats
from .tcc_questions import save_answer, mark_answered, reopen
from .models import EmailLog, VideoAnnouncement, ContentDigest
from . import member_emails, question_videos, playback_rules

# Only users with role "admin" can use /admin. They sign in with their normal
# site email and password; the login is kept in a signed Flask session cookie.

SESSION_KEY = "admin_user_id"


def current_admin():
    user_id = session.get(SESSION_KEY)
    if not user_id:
        return None
    user = db.session.get(User, user_id)
    if user is None or user.role != "admin" or user.is_suspended:
        session.pop(SESSION_KEY, None)
        return None
    return user


_PAGE_HEAD = """
<!doctype html>
<html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{{ title }}</title>
<style>
 body{font-family:system-ui,sans-serif;font-size:18px;background:#f6f3f3;margin:0;padding:40px 16px}
 form,.box{max-width:420px;margin:auto;background:#fff;padding:32px;border-radius:8px;box-shadow:0 2px 12px rgba(0,0,0,.1)}
 h1{color:#590d0d;font-size:26px;margin-top:0}
 label{display:block;margin:16px 0 6px;font-weight:600}
 input{width:100%;box-sizing:border-box;font-size:18px;padding:12px;border:1px solid #999;border-radius:6px}
 button{margin-top:24px;width:100%;min-height:52px;font-size:18px;background:#590d0d;color:#fff;border:0;border-radius:6px;cursor:pointer}
 .error{background:#fde8e8;color:#8a1111;padding:12px;border-radius:6px;margin-bottom:8px}
 .notice{background:#e8f4ea;color:#1d5427;padding:12px;border-radius:6px;margin-bottom:8px}
 .links{margin-top:20px;text-align:center}
 a{color:#590d0d}
</style></head><body>
"""

LOGIN_PAGE = _PAGE_HEAD + """
<form method="post">
  <h1>Admin Sign In</h1>
  {% if notice %}<div class="notice">{{ notice }}</div>{% endif %}
  {% if error %}<div class="error">{{ error }}</div>{% endif %}
  <input type="hidden" name="csrf_token" value="{{ csrf_token }}">
  <label for="email">Email</label>
  <input id="email" name="email" type="email" autocomplete="username" required value="{{ email or '' }}">
  <label for="password">Password</label>
  <input id="password" name="password" type="password" autocomplete="current-password" required>
  <button type="submit">Sign In</button>
  <div class="links"><a href="{{ url_for('admin.forgot_password') }}">Forgot password?</a></div>
</form></body></html>
"""

FORGOT_PAGE = _PAGE_HEAD + """
{% if sent %}
<div class="box">
  <h1>Check your email</h1>
  <p>If that email belongs to an administrator, a link to choose a new password is on its way.
     The link works once and expires in one hour.</p>
  <div class="links"><a href="{{ url_for('admin.login') }}">Back to sign in</a></div>
</div>
{% else %}
<form method="post">
  <h1>Forgot password</h1>
  {% if error %}<div class="error">{{ error }}</div>{% endif %}
  <p>Enter your admin email and we will send you a link to choose a new password.</p>
  <input type="hidden" name="csrf_token" value="{{ csrf_token }}">
  <label for="email">Email</label>
  <input id="email" name="email" type="email" autocomplete="username" required>
  <button type="submit">Send reset link</button>
  <div class="links"><a href="{{ url_for('admin.login') }}">Back to sign in</a></div>
</form>
{% endif %}
</body></html>
"""

RESET_PAGE = _PAGE_HEAD + """
{% if invalid %}
<div class="box">
  <h1>Link not valid</h1>
  <div class="error">This reset link has expired or was already used.</div>
  <div class="links"><a href="{{ url_for('admin.forgot_password') }}">Ask for a new link</a></div>
</div>
{% else %}
<form method="post">
  <h1>Choose a new password</h1>
  {% if error %}<div class="error">{{ error }}</div>{% endif %}
  <input type="hidden" name="csrf_token" value="{{ csrf_token }}">
  <input type="hidden" name="token" value="{{ token }}">
  <label for="password">New password (at least {{ min_length }} characters)</label>
  <input id="password" name="password" type="password" autocomplete="new-password" minlength="{{ min_length }}" required>
  <label for="confirm">Type it again</label>
  <input id="confirm" name="confirm" type="password" autocomplete="new-password" minlength="{{ min_length }}" required>
  <button type="submit">Save new password</button>
</form>
{% endif %}
</body></html>
"""


def _admin_reset_serializer():
    # Its own salt, so a member reset link can never be used here (or the other way round)
    return URLSafeTimedSerializer(os.environ.get("FLASK_APP_KEY", "sample key"), salt="admin-password-reset")


def make_admin_reset_token(user):
    # Part of the current password hash goes in the token, so the link stops working once it has been used
    return _admin_reset_serializer().dumps({"uid": user.id, "ph": user.password[-12:]})


def user_for_admin_reset_token(token):
    """The admin the token belongs to, or None if it is bad, older than an hour, or already used."""
    from .routes import RESET_TOKEN_MAX_AGE
    try:
        payload = _admin_reset_serializer().loads(token or "", max_age=RESET_TOKEN_MAX_AGE)
    except (BadSignature, SignatureExpired):
        return None
    user = db.session.get(User, payload.get("uid")) if isinstance(payload, dict) else None
    if user is None or user.role != "admin" or user.is_suspended or user.password[-12:] != payload.get("ph"):
        return None
    return user


class SecureIndexView(AdminIndexView):
    @expose('/')
    def index(self):
        if current_admin() is None:
            return redirect(url_for('.login', next=request.full_path))
        session.setdefault("admin_form_csrf", secrets.token_urlsafe(32))
        return self.render('admin/tcc_dashboard.html', stats=dashboard_stats(), settings=SiteSettings.get(),
                           csrf_token=session["admin_form_csrf"], frontend=os.getenv("FRONTEND_URL", "").rstrip("/"))

    def _checked_user(self, user_id):
        admin = current_admin()
        if admin is None:
            abort(403)
        token = session.get("admin_form_csrf")
        if not token or token != request.form.get("csrf_token"):
            abort(400)
        user = db.session.get(User, user_id)
        if user is None:
            abort(404)
        return admin, user

    @expose('/suspend/<int:user_id>', methods=['POST'])
    def suspend(self, user_id):
        admin, user = self._checked_user(user_id)
        if user.id == admin.id:
            flash("You cannot suspend your own account.", "error")
        else:
            suspend_user(user, request.form.get("reason"), admin)
            db.session.commit()
            flash(f"{user.email} is suspended. Undo this under Users (Unsuspend).")
        return redirect(url_for('.index'))

    @expose('/dismiss/<int:user_id>', methods=['POST'])
    def dismiss(self, user_id):
        _admin, user = self._checked_user(user_id)
        SecurityEvent.query.filter_by(user_id=user.id, is_reviewed=False).update({"is_reviewed": True})
        db.session.commit()
        flash(f"Marked {user.email}'s events as checked.")
        return redirect(url_for('.index'))

    @expose('/account/<int:user_id>')
    def account_events(self, user_id):
        """"See events": a plain-English summary of one member's flags and recent playback."""
        if current_admin() is None:
            return redirect(url_for('.login', next=request.full_path))
        user = db.session.get(User, user_id)
        if user is None:
            abort(404)
        session.setdefault("admin_form_csrf", secrets.token_urlsafe(32))
        return self.render('admin/tcc_account_events.html', member=user, summary=playback_rules.account_summary(user),
                           min_days=playback_rules.MIN_DAYS, lookback=playback_rules.LOOKBACK_DAYS,
                           csrf_token=session["admin_form_csrf"])

    @expose('/rules-check', methods=['GET', 'POST'])
    def rules_check(self):
        """What the new "Accounts to check" rules would have flagged from the existing logs, and clearing old flags."""
        if current_admin() is None:
            return redirect(url_for('.login', next=request.full_path))
        session.setdefault("admin_form_csrf", secrets.token_urlsafe(32))
        if request.method == "POST":
            if request.form.get("csrf_token") != session.get("admin_form_csrf"):
                abort(400)
            flash(f"Marked {playback_rules.clear_flags()} flag(s) as checked. Nobody was suspended.")
            return redirect(url_for('.rules_check'))
        days = min(max(request.args.get("days", playback_rules.LOOKBACK_DAYS, type=int), 1), 365)
        unchecked = SecurityEvent.query.filter(SecurityEvent.is_reviewed.is_(False),
                                               SecurityEvent.type.in_(playback_rules.FLAG_RULES + playback_rules.OLD_RULES)).count()
        return self.render('admin/tcc_rules_check.html', report=playback_rules.replay(days=days), unchecked=unchecked,
                           rules=playback_rules, csrf_token=session["admin_form_csrf"])

    @expose('/login', methods=['GET', 'POST'])
    @limiter.limit("10 per minute;50 per hour", methods=["POST"])
    def login(self):
        error = None
        email = None
        if request.method == 'POST':
            token = session.pop("admin_csrf", None)
            if not token or token != request.form.get("csrf_token"):
                error = "Your session expired. Please try again."
            else:
                email = (request.form.get("email") or "").strip().lower()
                password = request.form.get("password") or ""
                user = User.query.filter(func.lower(User.email) == email).first()
                # Only someone who knows the password learns whether the account is an admin or suspended
                password_ok = bool(user) and check_password_hash(user.password, password)
                if not password_ok:
                    # Name the email that was used, so a mistyped or autofilled address stands out
                    error = (f"Wrong password for {user.email}." if user else
                             f"There is no account with the email {email}. Check the spelling.")
                elif user.role != "admin":
                    error = (f"The password is right, but {user.email} is not an administrator "
                             f"(its role is {user.role}).")
                elif user.is_suspended:
                    error = "This administrator account is suspended."
                else:
                    session.clear()
                    session[SESSION_KEY] = user.id
                    user.last_login_at = datetime.utcnow()
                    db.session.commit()
                    next_url = request.args.get("next") or ""
                    # only allow redirects inside /admin
                    if not next_url.startswith("/admin"):
                        next_url = url_for(".index")
                    return redirect(next_url)
        session["admin_csrf"] = secrets.token_urlsafe(32)
        notice = "Your password has been changed. You can sign in now." if request.args.get("reset") == "1" else None
        return render_template_string(LOGIN_PAGE, title="Admin Sign In", error=error, notice=notice, email=email,
                                      csrf_token=session["admin_csrf"])

    @expose('/forgot-password', methods=['GET', 'POST'])
    @limiter.limit("5 per hour", methods=["POST"])
    def forgot_password(self):
        error = None
        if request.method == 'POST':
            token = session.pop("admin_csrf", None)
            if not token or token != request.form.get("csrf_token"):
                error = "Your session expired. Please try again."
            else:
                email = (request.form.get("email") or "").strip().lower()
                user = User.query.filter(func.lower(User.email) == email).first()
                # Same answer either way, so nobody can test which emails are admins
                if user and user.role == "admin" and not user.is_suspended:
                    self._send_reset_email(user)
                return render_template_string(FORGOT_PAGE, title="Check your email", sent=True)
        session["admin_csrf"] = secrets.token_urlsafe(32)
        return render_template_string(FORGOT_PAGE, title="Forgot password", sent=False, error=error,
                                      csrf_token=session["admin_csrf"])

    @staticmethod
    def _send_reset_email(user):
        from .send_email import send_email
        # The link uses the configured address, never the request's Host header
        link = f"{member_emails._backend()}/admin/reset-password?token={make_admin_reset_token(user)}"
        settings = SiteSettings.get()
        body = (
            f"Hello{(' ' + user.name) if user.name else ''},\n\n"
            f"Someone asked to reset the password for the {settings.app_name} admin account {user.email}.\n"
            f"To choose a new password, open this link within one hour. It works only once:\n\n{link}\n\n"
            f"If you did not ask for this, you can ignore this email; your password stays the same.\n"
        )
        try:
            send_email(recipient=user.email, subject=f"Reset your {settings.app_name} admin password", body=body)
        except Exception as e:
            print(f"Failed to send admin password reset email: {type(e).__name__}")

    @expose('/reset-password', methods=['GET', 'POST'])
    @limiter.limit("10 per hour", methods=["POST"])
    def reset_password(self):
        from .routes import MIN_PASSWORD_LENGTH
        token = request.values.get("token") or ""
        user = user_for_admin_reset_token(token)
        page = dict(title="Choose a new password", token=token, min_length=MIN_PASSWORD_LENGTH)
        if user is None:
            return render_template_string(RESET_PAGE, invalid=True, **page), 400
        error = None
        if request.method == 'POST':
            csrf = session.pop("admin_csrf", None)
            password = request.form.get("password") or ""
            if not csrf or csrf != request.form.get("csrf_token"):
                error = "Your session expired. Please try again."
            elif len(password) < MIN_PASSWORD_LENGTH:
                error = f"Password must be at least {MIN_PASSWORD_LENGTH} characters."
            elif password != request.form.get("confirm"):
                error = "The two passwords are not the same."
            else:
                user.password = generate_password_hash(password)
                db.session.commit()
                session.clear()  # sign out anyone who was signed in with the old password in this browser
                return redirect(url_for('.login', reset=1))
        session["admin_csrf"] = secrets.token_urlsafe(32)
        return render_template_string(RESET_PAGE, invalid=False, error=error, csrf_token=session["admin_csrf"], **page)

    @expose('/signout')
    def signout(self):
        session.pop(SESSION_KEY, None)
        return redirect(url_for('.login'))


class AdminOnlyMixin:
    def is_accessible(self):
        return current_admin() is not None

    def inaccessible_callback(self, name, **kwargs):
        return redirect(url_for('admin.login', next=request.full_path))


class SecureModelView(AdminOnlyMixin, ModelView):
    form_base_class = SecureForm  # CSRF protection on admin forms
    page_size = 50


def tier_choices(include_none_label):
    return [("", include_none_label)] + [(str(t.rank), f"{t.name} (level {t.rank})")
                                         for t in Tier.query.order_by(Tier.rank).all()]


class OptionalIntSelect(SelectField):
    """A drop-down whose empty choice saves as None."""
    def process_formdata(self, valuelist):
        self.data = int(valuelist[0]) if valuelist and valuelist[0] not in ("", "None") else None

    def pre_validate(self, form):
        pass


class UserAdmin(SecureModelView):
    column_list = ("id", "email", "name", "role", "plan", "tier_rank", "subscription_status", "paypal_subscription_id",
                   "granted_tier_rank",
                   "is_founding_member", "is_suspended", "flags", "created_at", "last_login_at")
    column_labels = {"tier_rank": "Paid level", "granted_tier_rank": "Free access level",
                     "granted_until": "Free access until", "is_suspended": "Suspended", "flags": "Security",
                     "plan": "Plan", "paypal_subscription_id": "PayPal subscription"}
    column_searchable_list = ("email", "name", "paypal_subscription_id")
    column_filters = ("is_suspended", "role", "tier_rank", "subscription_status", "is_founding_member",
                      "granted_tier_rank")
    column_default_sort = ("id", True)
    column_exclude_list = ("password",)
    form_columns = ("email", "name", "role", "granted_tier_rank", "granted_until", "is_suspended", "suspended_reason",
                    "tier_rank", "subscription_status", "paypal_subscription_id", "paid_through", "is_founding_member")
    form_widget_args = {"paypal_subscription_id": {"readonly": True}}
    form_overrides = {"granted_tier_rank": OptionalIntSelect}
    form_args = {
        "granted_tier_rank": {"label": "Give free access to level",
                              "description": "Use this to give a member access without paying (a gift, a scholarship, "
                                             "or while a PayPal problem is sorted out). PayPal never changes this."},
        "granted_until": {"description": "Leave empty for no end date."},
        "tier_rank": {"label": "Paid level (set by PayPal)",
                      "description": "Normally changed only by PayPal. To give access, use 'Give free access' above."},
        "subscription_status": {"description": "Normally changed only by PayPal."},
        "paypal_subscription_id": {"label": "PayPal subscription ID"},
        "suspended_reason": {"description": "Only admins see this."},
    }
    form_choices = {
        "role": [("member", "Member"), ("teacher", "Teacher"), ("admin", "Admin")],
        "subscription_status": [(s, s) for s in ("none", "active", "past_due", "cancelled", "expired")],
    }

    def _flags(view, context, model, name):
        count = SecurityEvent.query.filter_by(user_id=model.id, is_reviewed=False).count()
        if not count:
            return ""
        return Markup(f'<a href="{url_for("securityevent.index_view", search=model.email)}">'
                      f'<span class="label label-danger">{count} to check</span></a>')

    def _plan(view, context, model, name):
        # "Free" for accounts on the Free plan (no paid or school-given level)
        return model.plan_name

    def _paypal(view, context, model, name):
        link = url_for(".link_paypal", user_id=model.id)
        sub_id = Markup.escape(model.paypal_subscription_id or "")
        return Markup(f'{sub_id} <a href="{link}" class="small">{"Re-check" if sub_id else "Link"} PayPal</a>')

    column_formatters = {"flags": _flags, "plan": _plan, "paypal_subscription_id": _paypal}

    def _set_tier_choices(self, form):
        form.granted_tier_rank.choices = tier_choices("No free access")
        return form

    def create_form(self, obj=None):
        return self._set_tier_choices(super().create_form(obj))

    def edit_form(self, obj=None):
        form = self._set_tier_choices(super().edit_form(obj))
        if obj is not None:
            form.paypal_subscription_id.description = Markup(
                f'Set by PayPal. <a href="{url_for(".link_paypal", user_id=obj.id)}">Link PayPal subscription</a> '
                'to attach a payment that did not reach this account.')
        return form

    def on_model_change(self, form, model, is_created):
        if is_created:
            raise ValidationError("Members create their own accounts on the website.")
        if "is_suspended" in form and form.is_suspended.object_data != form.is_suspended.data:
            admin = current_admin()
            if model.is_suspended:
                if admin and model.id == admin.id:
                    raise ValidationError("You cannot suspend your own account.")
                suspend_user(model, model.suspended_reason, admin)
            else:
                unsuspend_user(model, admin)

    def on_model_delete(self, model):
        """A deleted account takes its questions with it (they would otherwise block the delete). Their video files
        go in after_model_delete, once the delete has really worked, so a failed delete loses nothing."""
        model._question_video_keys = [q.member_video_key for q in question_videos.live_videos(model)]
        Question.query.filter_by(user_id=model.id).delete()

    def after_model_delete(self, model):
        for key in getattr(model, "_question_video_keys", []):
            try:
                question_videos.delete_file(key)
            except question_videos.STORAGE_ERRORS as e:
                # No question points at the file any more, so the next purge removes it as abandoned
                print(f"Could not delete a deleted member's video now: {e}")

    @action("link_paypal", "Link PayPal subscription")
    def action_link_paypal(self, ids):
        if len(ids) != 1:
            flash("Choose exactly one account to link a PayPal subscription to.", "error")
            return redirect(url_for(".index_view"))
        return redirect(url_for(".link_paypal", user_id=int(ids[0])))

    @expose('/link-paypal/<int:user_id>', methods=['GET', 'POST'])
    def link_paypal(self, user_id):
        """Attach a PayPal subscription (checked with PayPal: must be ACTIVE and on one of our plans) to a member."""
        from .tcc_payments import link_subscription
        from . import paypal
        user = db.session.get(User, user_id)
        if user is None:
            abort(404)
        session.setdefault("admin_form_csrf", secrets.token_urlsafe(32))
        result = None
        entered = user.paypal_subscription_id or ""
        if request.method == "POST":
            if request.form.get("csrf_token") != session.get("admin_form_csrf"):
                abort(400)
            entered = (request.form.get("subscription_id") or "").strip()
            ok, message = link_subscription(user, entered)
            result = {"ok": ok, "message": message}
            db.session.refresh(user)
        return self.render_string(LINK_PAYPAL_PAGE, user=user, result=result, entered=entered,
                                  mode="LIVE" if paypal.is_live() else "SANDBOX",
                                  csrf_token=session["admin_form_csrf"])

    def render_string(self, source, **kwargs):
        """Like self.render, but for a template kept in this file."""
        kwargs.update(admin_view=self, admin_base_template=self.admin.base_template, h=admin_helpers,
                      get_url=self.get_url, config=current_app.config,
                      _gettext=admin_babel.gettext, _ngettext=admin_babel.ngettext)
        kwargs.update(self._template_args)
        return render_template_string(source, **kwargs)

    @action("suspend", "Suspend", "Suspend the selected accounts? They are stopped from watching right away and cannot sign in.")
    def action_suspend(self, ids):
        admin = current_admin()
        users = [u for u in User.query.filter(User.id.in_(ids)).all() if u.id != admin.id]
        for user in users:
            suspend_user(user, "Suspended from the Users list", admin)
        db.session.commit()
        flash(f"{len(users)} account(s) suspended.")

    @action("unsuspend", "Unsuspend", "Allow the selected accounts to sign in and watch again?")
    def action_unsuspend(self, ids):
        admin = current_admin()
        users = User.query.filter(User.id.in_(ids), User.is_suspended.is_(True)).all()
        for user in users:
            unsuspend_user(user, admin)
        db.session.commit()
        flash(f"{len(users)} account(s) unsuspended.")


LINK_PAYPAL_PAGE = """{% extends 'admin/master.html' %}
{% block body %}
<div style="font-size:16px;max-width:760px">
  <h2>Link PayPal subscription</h2>
  <p><strong>{{ user.email }}</strong> (user {{ user.id }}{% if user.name %}, {{ user.name }}{% endif %})</p>
  {% if result %}
    <div class="alert {{ 'alert-success' if result.ok else 'alert-danger' }}">{{ result.message }}</div>
  {% endif %}
  <table class="table table-bordered" style="max-width:600px">
    <tr><th>PayPal subscription</th><td>{{ user.paypal_subscription_id or '—' }}</td></tr>
    <tr><th>Plan</th><td>{{ user.current_plan.tier.name ~ ' (' ~ user.current_plan.interval ~ 'ly, $' ~ user.current_plan.price ~ ')' if user.current_plan else '—' }}</td></tr>
    <tr><th>Paid level</th><td>{{ user.tier_rank }}</td></tr>
    <tr><th>Subscription status</th><td>{{ user.subscription_status }}</td></tr>
    <tr><th>Paid through</th><td>{{ user.paid_through.strftime('%b %d, %Y') if user.paid_through else '—' }}</td></tr>
    <tr><th>Next PayPal payment</th><td>{{ user.next_billing_at.strftime('%b %d, %Y') if user.next_billing_at else '—' }}</td></tr>
    <tr><th>Free access</th><td>{{ 'level ' ~ user.granted_tier_rank if user.granted_tier_rank else 'none' }}{{ ' until ' ~ user.granted_until.strftime('%b %d, %Y') if user.granted_until else '' }} (not changed here)</td></tr>
  </table>
  <form method="post" class="form-inline">
    <input type="hidden" name="csrf_token" value="{{ csrf_token }}">
    <label for="subscription_id">PayPal subscription ID</label>
    <input id="subscription_id" name="subscription_id" class="form-control" style="width:260px" placeholder="I-XXXXXXXXXXXX"
           value="{{ entered }}" required>
    <button type="submit" class="btn btn-primary">Check with PayPal and link</button>
  </form>
  <p class="help-block">PayPal mode: <strong>{{ mode }}</strong>. The subscription must be ACTIVE in PayPal and on one of the plans
    in Plans and Prices. This sets the PayPal subscription, plan, paid level, status and paid-through date. It never cancels
    anything in PayPal and never changes free access.</p>
  <p><a href="{{ url_for('.edit_view', id=user.id) }}">Edit this account</a> · <a href="{{ url_for('.index_view') }}">Back to Users</a></p>
</div>
{% endblock %}
"""


SECTION_CHOICES = [("beginner", "Beginner"), ("intermediate", "Intermediate"), ("advanced", "Advanced"),
                   ("qigong", "Qigong"), (CORNER_SECTION, "Vincent's Channel")]


class EmailsView(AdminOnlyMixin, BaseView):
    """Member emails: the weekly "New this week" digest (preview, Send now, log), what was sent, and test sends."""

    def _csrf(self):
        session.setdefault("admin_form_csrf", secrets.token_urlsafe(32))
        return session["admin_form_csrf"]

    def _check_csrf(self):
        token = session.get("admin_form_csrf")
        if not token or token != request.form.get("csrf_token"):
            abort(400)

    @expose('/')
    def index(self):
        kind = request.args.get("kind") or ""
        logs = EmailLog.query
        if kind:
            logs = logs.filter(EmailLog.kind == kind)
        logs = logs.order_by(EmailLog.created_at.desc(), EmailLog.id.desc()).limit(300).all()
        digests = []
        for d in ContentDigest.query.order_by(ContentDigest.created_at.desc(), ContentDigest.id.desc()).limit(20).all():
            counts = d.counts()
            titles = [a.title for a in Article.query.filter(Article.id.in_(d.article_ids or [0])).all()] + \
                     [v.title for v in Video.query.filter(Video.id.in_(d.video_ids or [0])).all()]
            digests.append({"d": d, "counts": counts, "titles": titles,
                            "reason": member_emails.digest_waiting_reason(d, counts)})
        announcements = []  # the old one-email-per-video announcements, kept as history
        for a in VideoAnnouncement.query.order_by(VideoAnnouncement.created_at.desc()).limit(10).all():
            counts = a.counts()
            announcements.append({"a": a, "counts": counts, "reason": member_emails.waiting_reason(a, counts)})
        articles, videos = member_emails.pending_content()
        return self.render('admin/tcc_emails.html', logs=logs, kind=kind, kinds=member_emails.KINDS,
                           digests=digests, announcements=announcements, pending_articles=articles,
                           pending_videos=videos, csrf_token=self._csrf(),
                           sent_24h=member_emails.sent_last_24h(), daily_limit=member_emails.DAILY_LIMIT,
                           reserve=member_emails.RESERVE, admin=current_admin(),
                           recipients=member_emails.recipients_query().count())

    @expose('/digest/preview')
    def digest_preview(self):
        """The next "New this week" email as a member would get it: ?plan=free or ?plan=top."""
        articles, videos = member_emails.pending_content()
        if not articles and not videos:
            return "<p style=\"font:18px Arial;padding:20px\">Nothing new yet: there is no email to preview.</p>"
        top = Tier.query.order_by(Tier.rank.desc()).first()
        rank = (top.rank if top else 1) if request.args.get("plan") == "top" else 0
        subject, (plain, page), _ = member_emails.digest_email(current_admin(), articles, videos, rank=rank)
        return page

    @expose('/digest/send', methods=['POST'])
    def digest_send(self):
        self._check_csrf()
        digest, reason = member_emails.queue_digest("manual", current_admin())
        if digest is None:
            flash(reason, "error")
        else:
            flash(f"\"New this week\" is on its way to {digest.total} member(s), a few at a time "
                  f"({len(digest.article_ids)} article(s), {len(digest.video_ids)} video(s)).")
        return redirect(url_for('.index'))

    @expose('/test/<kind>', methods=['POST'])
    def send_test(self, kind):
        self._check_csrf()
        admin = current_admin()
        if kind not in member_emails.KINDS:
            abort(404)
        top = Tier.query.order_by(Tier.rank.desc()).first()
        plan, rank = (top.name, top.rank) if top else ("Member", 1)
        headers = None
        video = None
        if kind == "welcome_free":
            subject, content = member_emails.welcome_free(admin)
        elif kind == "welcome_paid":
            subject, content = member_emails.welcome_paid(admin, plan, rank)
        elif kind == "upgrade":
            subject, content = member_emails.upgrade_email(admin, plan, rank)
        elif kind == "cancelled":
            subject, content = member_emails.cancelled_email(admin, until=(datetime.utcnow().replace(day=1)).strftime("%B 28, %Y"))
        elif kind == "payment_failed":
            subject, content = member_emails.payment_failed_email(admin)
        elif kind == "digest":
            articles, videos = member_emails.pending_content()
            if not articles and not videos:
                last = member_emails.latest_digest()  # nothing new: show the last one instead
                articles, videos = member_emails.digest_content(last) if last else ([], [])
            if not articles and not videos:
                flash("There is nothing to put in a test digest yet.", "error")
                return redirect(url_for('.index'))
            subject, content, headers = member_emails.digest_email(admin, articles, videos, rank=rank)
        else:
            abort(404)
        ok = member_emails.deliver(kind, admin.email, f"[TEST] {subject}", content, user=admin, video=video,
                                   is_test=True, headers=headers)
        flash(f"Test \"{member_emails.KINDS[kind]}\" email sent to {admin.email}." if ok
              else "The test email could not be sent. See the log below.", None if ok else "error")
        return redirect(url_for('.index'))


class VideoAdmin(SecureModelView):
    column_list = ("id", "title", "slug", "section", "tier_rank", "status", "is_published",
                   "is_free_sample", "publish_at", "sort_order")
    column_searchable_list = ("title", "slug")
    column_filters = ("section", "status", "is_published", "is_free_sample")
    column_default_sort = ("sort_order", False)
    form_excluded_columns = ("encryption_key_enc", "description", "url", "streaming_url", "duration",
                             "is_downloadable", "price", "purchases", "tags", "upload_id", "uploader",
                             "announce_choice")
    column_exclude_list = ("encryption_key_enc",)
    form_choices = {
        "section": SECTION_CHOICES,
        "status": [(s, s) for s in ("placeholder", "uploading", "processing", "ready", "failed")],
    }
    form_args = {"digest_sent_at": {
        "label": "In the weekly email on",
        "description": "When this video went into a \"New this week\" email. Empty: it goes into the next one "
                       "once members can see it. Clear it to include the video again."}}

    def after_model_change(self, form, model, is_created):
        was = getattr(getattr(form, "is_published", None), "object_data", None)
        if model.is_published and not was and model.digest_sent_at is None:
            flash(f'"{model.title}" is published. It will be in the next "New this week" email to members '
                  '(Emails page: "Send digest now" to send it today).')


class ArticleAdmin(SecureModelView):
    column_list = ("id", "title", "author", "section", "category", "members_only", "status", "publish_at", "read_count")
    column_searchable_list = ("title", "author")
    column_filters = ("members_only", "status", "category", "section")
    form_choices = {"status": [("draft", "Draft"), ("scheduled", "Scheduled"), ("published", "Published")]}


class ArticleBulkImportView(AdminOnlyMixin, BaseView):
    """Many Word files (.doc or .docx) at once: each becomes a members-only article, converted like the Studio upload."""

    def _csrf(self):
        session.setdefault("admin_form_csrf", secrets.token_urlsafe(32))
        return session["admin_form_csrf"]

    @expose('/', methods=['GET', 'POST'])
    def index(self):
        from .article_batches import import_word_files, MAX_BULK_FILES, BULK_EXTENSIONS
        from .article_import import MAX_DOCUMENT_BYTES
        settings = SiteSettings.query.first()
        categories = list((settings.article_categories if settings else None) or [])
        rows, error = None, None
        if request.method == 'POST':
            if not session.get("admin_form_csrf") or request.form.get("csrf_token") != session.get("admin_form_csrf"):
                abort(400)
            category = request.form.get("category") or ""
            uploads = [f for f in request.files.getlist("files") if f and f.filename]
            if category not in categories:
                error = "Please choose a category."
            elif not uploads:
                error = "Please choose one or more Word files."
            elif len(uploads) > MAX_BULK_FILES:
                error = f"Please choose at most {MAX_BULK_FILES} files at a time."
            else:
                files, too_big = [], []
                for f in uploads:
                    data = f.read(MAX_DOCUMENT_BYTES + 1)
                    (too_big if len(data) > MAX_DOCUMENT_BYTES else files).append((f.filename, data))
                from .tcc_studio import _store_document_photo

                def save_photo(raw):
                    try:
                        return _store_document_photo(raw)
                    except Exception as e:  # storage not reachable: the article is still saved, without the photo
                        print(f"Bulk import photo skipped: {type(e).__name__}: {e}")
                        return None
                rows = import_word_files(files, category, publish=request.form.get("publish") != "draft",
                                         save_photo=save_photo)
                rows += [{"file": name, "title": "", "status": "error", "id": None,
                          "message": "Bigger than 25 MB."} for name, _ in too_big]
        return self.render('admin/tcc_article_import.html', categories=categories, rows=rows, error=error,
                           csrf_token=self._csrf(), accept=",".join(BULK_EXTENSIONS), max_files=MAX_BULK_FILES,
                           frontend=os.getenv("FRONTEND_URL", "").rstrip("/"))


class SiteSettingsAdmin(SecureModelView):
    can_create = False
    can_delete = False
    column_list = ("app_name", "school_name", "contact_phone", "contact_email", "founding_member_end_date")
    form_args = {
        "founding_member_end_date": {"description": "Members who subscribe before this date are founding members and "
                                                    "keep their price for life. Empty = the founding offer is open with no end date yet."},
        "notification_email": {"description": "Gets emails about new subscribers, cancellations and member questions. "
                                              "Never shown on the website."},
        "video_watermark": {"description": "Show the member's email and number moving over videos while they play. "
                                           "The Terms of Use and Privacy pages mention the watermark only while this is on."},
        "refund_days": {"label": "Refund days",
                        "description": "Refund policy: members get a full refund if they email within this many days "
                                       "of their first payment. Shown on the Refunds page."},
        "question_videos_per_month": {
            "label": "Ask Vincent videos per month",
            "description": "How many practice videos one paying member can send with their questions each calendar "
                           "month. 0 turns off new videos. Changing this takes effect straight away.",
            "validators": [NumberRange(min=0, max=100)]},
        "video_sections": {"description": 'List of {"key", "label", "tier_rank"}. Keys must not change once videos use them '
                                          '(Vincent\'s Channel keeps the key "vincents-corner").'},
        "corner_name": {"label": "Channel name", "description": "The name of Vincent's Channel in the menu, on the channel "
                                                               "page and in the weekly email."},
        "corner_categories": {"label": "Channel categories",
                              "description": 'The channel\'s tabs and the Studio\'s "Type of video" list, e.g. '
                                             '["Prague Workshop", "Explanation", "Demonstration", "Tip", "Correction", "Q&A", "Other"].'},
        "channel_banner_url": {"label": "Channel banner picture",
                               "description": "Address of a wide picture across the top of the channel page (about 2560 x 420 "
                                              "pixels). Empty = a plain banner in the site color."},
        "channel_description": {"label": "Channel description",
                                "description": "One line under the channel name on the channel page."},
    }


class TierAdmin(SecureModelView):
    column_list = ("name", "rank", "description", "sort_order")
    column_default_sort = ("rank", False)
    form_excluded_columns = ("plans",)


class PlanAdmin(SecureModelView):
    column_list = ("tier", "interval", "price", "paypal_plan_id", "paypal_sandbox_plan_id", "is_active", "is_founding",
                   "created_at")
    column_default_sort = ("created_at", True)
    column_filters = ("is_active", "is_founding", "interval")
    form_choices = {"interval": [("month", "Monthly"), ("year", "Yearly")]}
    form_args = {
        "price": {"description": "A price already set up in PayPal cannot change. To change a price: untick 'Is Active' "
                                 "on the old plan, add a new plan with the new price, then run "
                                 "scripts/create_paypal_plans.py. Members on the old plan keep their price."},
        "is_active": {"description": "Offered to new members. Old plans stay for members already on them."},
        "is_founding": {"description": "The plan new members get while the founding offer is open."},
        "paypal_plan_id": {"description": "Live PayPal plan. Filled in by scripts/create_paypal_plans.py (starts with P-)."},
        "paypal_sandbox_plan_id": {"description": "PayPal sandbox (test) plan. Filled in by scripts/create_paypal_plans.py "
                                                  "while PAYPAL_MODE=sandbox."},
    }

    def on_model_change(self, form, model, is_created):
        if not is_created and (model.paypal_plan_id or model.paypal_sandbox_plan_id) and form.price.object_data is not None \
                and form.price.object_data != form.price.data:
            raise ValidationError("This price is already set up in PayPal and cannot change. Untick 'Is Active' on "
                                  "this plan and add a new plan with the new price instead.")


class SecurityEventAdmin(SecureModelView):
    can_create = False
    can_edit = False
    column_list = ("created_at", "user", "type", "details", "is_reviewed")
    column_labels = {"user": "Member", "type": "What happened", "is_reviewed": "Checked"}
    column_default_sort = ("created_at", True)
    column_searchable_list = ("user.email", "user.name")
    column_filters = ("is_reviewed", "type", "created_at")
    column_formatters = {
        "user": lambda v, c, m, n: m.user.email if m.user else "",
        "type": lambda v, c, m, n: EVENT_LABELS.get(m.type, m.type),
    }

    @action("reviewed", "Mark as checked", "Mark the selected events as checked?")
    def action_reviewed(self, ids):
        count = SecurityEvent.query.filter(SecurityEvent.id.in_(ids)).update({"is_reviewed": True}, synchronize_session=False)
        db.session.commit()
        flash(f"{count} event(s) marked as checked.")

    @action("suspend", "Suspend these members", "Suspend the members of the selected events? They are stopped from watching right away.")
    def action_suspend(self, ids):
        admin = current_admin()
        user_ids = {e.user_id for e in SecurityEvent.query.filter(SecurityEvent.id.in_(ids)).all() if e.user_id}
        users = [u for u in User.query.filter(User.id.in_(user_ids)).all() if u.id != admin.id and not u.is_suspended]
        for user in users:
            suspend_user(user, "Suspended from Security Events", admin)
        db.session.commit()
        flash(f"{len(users)} account(s) suspended.")


CHANNEL_NAME = "Vincent's Channel"
QUESTION_FILTERS = (("new", "New"), ("answered", "Answered"), ("ideas", "Ideas for the channel"), ("all", "All"))


class QuestionsInbox(AdminOnlyMixin, BaseView):
    """Ask Vincent inbox: newest first. Answer here (shown under the member's My questions and emailed to them),
    mark answered (for example after replying by email), or keep it as an idea for a channel video."""

    def _csrf(self):
        session.setdefault("admin_form_csrf", secrets.token_urlsafe(32))
        return session["admin_form_csrf"]

    @expose('/')
    def index(self):
        show = request.args.get("show", "new")
        if show not in dict(QUESTION_FILTERS):
            show = "new"
        query = Question.query
        if show == "new":
            query = query.filter_by(status="new")
        elif show == "answered":
            query = query.filter_by(status="answered")
        elif show == "ideas":
            query = query.filter(Question.is_corner_idea.is_(True))
        questions = query.order_by(Question.created_at.desc(), Question.id.desc()).limit(300).all()
        # The link in the email to the teacher opens one question, and survives the sign-in page
        one_question = request.args.get("q", type=int)
        if one_question:
            show = "all"
            questions = Question.query.filter_by(id=one_question).all()
        viewer = current_admin()
        member_videos = {q.id: question_videos.member_video_json(q, viewer) for q in questions if q.member_video_key}
        counts = {"new": Question.query.filter_by(status="new").count(),
                  "ideas": Question.query.filter(Question.is_corner_idea.is_(True)).count()}
        return self.render('admin/tcc_questions.html', questions=questions, show=show, filters=QUESTION_FILTERS,
                           counts=counts, csrf_token=self._csrf(), settings=SiteSettings.get(),
                           member_videos=member_videos, one_question=one_question)

    @expose('/<int:question_id>', methods=['POST'])
    def update(self, question_id):
        token = session.get("admin_form_csrf")
        if not token or token != request.form.get("csrf_token"):
            abort(400)
        question = db.session.get(Question, question_id)
        if question is None:
            abort(404)
        do = request.form.get("do")
        who = question.user.name or question.user.email if question.user else "the member"
        if do == "answer":
            already_emailed = question.member_notified_at
            error = save_answer(question, request.form.get("answer") or "")
            if error:
                db.session.rollback()
                flash("Please type an answer first.", "error")
            else:
                db.session.commit()
                if question.member_notified_at and not already_emailed:
                    sent = " It was also emailed to them."
                elif already_emailed:
                    sent = " (They were already emailed about this answer, so no second email was sent.)"
                elif question.user and question.user.email_answers is False:
                    sent = " (They turned off answer emails, so no email was sent.)"
                else:
                    sent = " (The email could not be sent.)"
                flash(f"Answer saved. {who} can see it under My questions.{sent}")
        elif do == "answered":
            mark_answered(question)
            db.session.commit()
            flash("Marked as answered.")
        elif do == "reopen":
            reopen(question)
            db.session.commit()
            flash("Marked as new again.")
        elif do == "idea":
            question.is_corner_idea = not question.is_corner_idea
            db.session.commit()
            flash(f"Kept as an idea for {SiteSettings.get().corner_name or CHANNEL_NAME}." if question.is_corner_idea
                  else "No longer marked as an idea.")
        return redirect(url_for('.index', show=request.args.get("show", "new")) + f"#q{question.id}")


class EncodingJobAdmin(SecureModelView):
    can_create = False
    column_list = ("id", "video", "status", "attempts", "error", "created_at", "started_at", "finished_at")
    column_default_sort = ("id", True)
    column_filters = ("status",)
    column_formatters = {"video": lambda v, c, m, n: m.video.title if m.video else ""}
    form_columns = ("status", "attempts")
    form_choices = {"status": [(s, s) for s in ("queued", "running", "done", "failed")]}

    @action("retry", "Try again", "Prepare the selected failed videos again?")
    def action_retry(self, ids):
        count = 0
        for job in EncodingJob.query.filter(EncodingJob.id.in_(ids), EncodingJob.status == "failed").all():
            video = job.video
            if video is None or not video.master_r2_key:
                continue
            video.status, video.failure_reason = "processing", None
            db.session.add(EncodingJob(video_id=video.id, status="queued"))
            count += 1
        db.session.commit()
        flash(f"{count} video(s) will be prepared again by the worker.")


class ReadOnlyAdmin(SecureModelView):
    can_create = False
    can_edit = False


class LogoutView(AdminOnlyMixin, BaseView):
    @expose('/')
    def index(self):
        return redirect(url_for('admin.signout'))


def setup_admin(app):
    app.secret_key = os.environ.get('FLASK_APP_KEY', 'sample key')
    app.config['FLASK_ADMIN_SWATCH'] = 'cerulean'

    admin = Admin(
        app,
        name='Gin Soon Admin',
        template_mode='bootstrap3',
        index_view=SecureIndexView(name="Dashboard"),
    )

    tcc = "The Tai Chi Company"
    admin.add_view(SiteSettingsAdmin(SiteSettings, db.session, name="Site Settings", category=tcc))
    admin.add_view(UserAdmin(User, db.session, name="Users", category=tcc))
    admin.add_view(TierAdmin(Tier, db.session, name="Tiers", category=tcc))
    admin.add_view(PlanAdmin(Plan, db.session, name="Plans and Prices", category=tcc))
    admin.add_view(VideoAdmin(Video, db.session, name="Videos", category=tcc))
    admin.add_view(EncodingJobAdmin(EncodingJob, db.session, name="Encoding Jobs", category=tcc))
    admin.add_view(QuestionsInbox(name="Questions", endpoint="questions", category=tcc))
    admin.add_view(EmailsView(name="Emails", endpoint="emails", category=tcc))
    admin.add_view(SecurityEventAdmin(SecurityEvent, db.session, name="Security Events", category=tcc))
    admin.add_view(ReadOnlyAdmin(PlaybackSession, db.session, name="Playback Sessions", category=tcc))
    admin.add_view(ReadOnlyAdmin(WebhookEvent, db.session, name="Webhook Events", category=tcc))

    admin.add_view(ArticleAdmin(Article, db.session, name="Article", category="Articles"))
    admin.add_view(ArticleBulkImportView(name="Bulk import", endpoint="article_import", category="Articles"))
    admin.add_view(SecureModelView(Class, db.session))
    admin.add_view(SecureModelView(Book, db.session))

    admin.add_view(LogoutView(name='Logout', endpoint='logout'))

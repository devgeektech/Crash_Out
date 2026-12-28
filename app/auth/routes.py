"""
Login / signup / settings UI routes.
"""
from __future__ import annotations

import os
from typing import Any, Dict, Optional
from urllib.parse import quote, unquote

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates

from app.auth.middleware import JWT_COOKIE_NAME, get_current_user, login_user, logout_user
from app.auth.users import (
    apply_user_credentials_to_config,
    authenticate,
    change_password,
    get_settings,
    settings_public_view,
    update_notification_settings,
    update_openai_settings,
    update_profile,
    update_vidu_settings,
)
from app.config import config
from app.engines.factory import engine_display_name, video_engine_mode
from app.engines.vidu_models import (
    VIDU_REFERENCE_MODELS,
    VIDU_RESOLUTIONS,
    VIDU_VIDEO_MODELS,
    options_with_current,
)

OPENAI_MODELS = [
    ("gpt-4o", "GPT-4o (Omni Flagship — Fast & High Quality)"),
    ("gpt-4o-mini", "GPT-4o Mini (Affordable & Ultra-Fast)"),
    ("gpt-4.1", "GPT-4.1 (Next-Gen Reasoning & Creative Agent)"),
    ("gpt-4.1-turbo", "GPT-4.1 Turbo (Fast Script & Merch Architecture)"),
    ("gpt-6-luna", "GPT-6 Luna (Experimental Multi-Agent Creative)"),
]

TEMPLATES_DIR = os.path.join(os.path.dirname(os.path.dirname(__file__)), "templates")
STATIC_CSS_PATH = os.path.join(os.path.dirname(os.path.dirname(__file__)), "static", "css", "app.css")
templates = Jinja2Templates(directory=TEMPLATES_DIR)


def _static_cache_bust() -> str:
    try:
        return str(int(os.path.getmtime(STATIC_CSS_PATH)))
    except OSError:
        return "1"


def _get_total_credits_used() -> float:
    try:
        from app.ui import _get_total_credits_used as cached

        return float(cached())
    except Exception:
        return 0.0


def _get_unread_notifications_count(user_id: Optional[int] = None) -> int:
    try:
        from app.ui import _get_unread_notifications_count as cached

        return int(cached(user_id))
    except Exception:
        return 0


def _get_pending_hitl_count(user_id: Optional[int] = None) -> int:
    try:
        from app.ui import _get_pending_hitl_count as cached

        return int(cached(user_id))
    except Exception:
        return 0


def _get_vidu_credit_balance() -> Dict[str, Any]:
    try:
        from app.ui import _get_vidu_credit_balance as cached

        return dict(cached())
    except Exception:
        return {
            "ok": False,
            "available": False,
            "remaining": None,
            "threshold": 5000,
            "is_low": False,
            "error": "unavailable",
        }


def _newsletter_page_enabled() -> bool:
    try:
        from app.ui import NEWSLETTER_PAGE_ENABLED

        return bool(NEWSLETTER_PAGE_ENABLED)
    except Exception:
        return False


# The sidebar in base.html calls these, so this renderer needs them as well as app/ui.py's.
templates.env.globals["newsletter_page_enabled"] = _newsletter_page_enabled
templates.env.globals["static_cache_bust"] = _static_cache_bust
templates.env.globals["get_total_credits_used"] = _get_total_credits_used
templates.env.globals["get_pending_hitl_count"] = _get_pending_hitl_count
templates.env.globals["get_unread_notifications_count"] = _get_unread_notifications_count
templates.env.globals["get_vidu_credit_balance"] = _get_vidu_credit_balance

router = APIRouter(tags=["auth"])


def _safe_next(raw: Optional[str]) -> str:
    value = unquote((raw or "").strip()) or "/"
    if not value.startswith("/") or value.startswith("//"):
        return "/"
    if value.startswith("/login") or value.startswith("/signup"):
        return "/"
    return value


def _auth_ctx(request: Request, page: str, **extra: Any) -> Dict[str, Any]:
    ctx = {
        "request": request,
        "page": page,
        "error": extra.pop("error", None),
        "toast": extra.pop("toast", None),
        "toast_kind": extra.pop("toast_kind", "info"),
        "next": extra.pop("next", "/"),
        "viewing_stage": 0,
    }
    ctx.update(extra)
    return ctx


def _settings_ctx(request: Request, **extra: Any) -> Dict[str, Any]:
    user = get_current_user(request)
    if not user:
        return {}
    settings = get_settings(user.id)
    public = settings_public_view(settings)
    selected_model = public.get("vidu_model") or config.vidu_model or "viduq4-preview"
    selected_ref = (
        public.get("vidu_reference_model")
        or config.vidu_reference_model
        or selected_model
    )
    selected_res = public.get("vidu_resolution") or config.vidu_resolution or "540p"
    selected_openai_model = public.get("openai_model") or config.openai_model or "gpt-4o"
    try:
        from app.publish.credentials import publishing_credentials_status

        publish_credentials = publishing_credentials_status(user_id=user.id)
    except Exception:
        publish_credentials = {}
    return {
        "request": request,
        "page": "settings",
        "user": user,
        "settings": public,
        "publish_credentials": publish_credentials,
        "vidu_model_options": options_with_current(VIDU_VIDEO_MODELS, selected_model),
        "vidu_reference_model_options": options_with_current(
            VIDU_REFERENCE_MODELS, selected_ref
        ),
        "vidu_resolution_options": options_with_current(VIDU_RESOLUTIONS, selected_res),
        "selected_vidu_model": selected_model,
        "selected_vidu_reference_model": selected_ref,
        "selected_vidu_resolution": selected_res,
        "openai_model_options": options_with_current(OPENAI_MODELS, selected_openai_model),
        "selected_openai_model": selected_openai_model,
        "has_env_openai_key": bool(os.getenv("OPENAI_API_KEY", "").strip()),
        "platform": {
            "video_engine": video_engine_mode(),
            "engine_name": engine_display_name(),
            "vidu_model": config.vidu_model,
            "vidu_has_key": bool(config.vidu_api_key) or public["has_vidu_key"],
            "openai_has_key": bool(config.openai_api_key) or public["has_openai_key"] or bool(os.getenv("OPENAI_API_KEY", "").strip()),
            "openai_model": config.openai_model or selected_openai_model,
        },
        "pending_hitl_count": _get_pending_hitl_count(user.id),
        "unread_notifications_count": _get_unread_notifications_count(user.id),
        "total_credits_used": _get_total_credits_used(),
        "vidu_credit_balance": _get_vidu_credit_balance(),
        "toast": extra.pop("toast", None),
        "toast_kind": extra.pop("toast_kind", "info"),
        "error": extra.pop("error", None),
        "viewing_stage": 0,
        "revision_notes": [],
        "production_statuses": [],
        "library_characters": [],
        "episode_list": [],
        **extra,
    }


@router.get("/login", response_class=HTMLResponse)
def login_page(request: Request, next: Optional[str] = None):
    if get_current_user(request):
        return RedirectResponse(_safe_next(next), status_code=303)
    return templates.TemplateResponse(
        request,
        "auth_login.html",
        _auth_ctx(request, "login", next=_safe_next(next)),
    )


@router.post("/login", response_class=HTMLResponse)
def login_submit(
    request: Request,
    email: str = Form(...),
    password: str = Form(...),
    next: str = Form("/"),
):
    user = authenticate(email, password)
    if not user:
        return templates.TemplateResponse(
            request,
            "auth_login.html",
            _auth_ctx(
                request,
                "login",
                error="Invalid email or password.",
                next=_safe_next(next),
                email=email,
            ),
            status_code=400,
        )
    token = login_user(request, user)
    response = RedirectResponse(_safe_next(next), status_code=303)
    response.set_cookie(
        key=JWT_COOKIE_NAME,
        value=token,
        httponly=True,
        samesite="lax",
        max_age=86400 * 7,  # 7 days
    )
    return response


@router.post("/api/auth/token")
def api_auth_token(
    email: str = Form(...),
    password: str = Form(...),
):
    """API endpoint to obtain a JWT access token programmatically."""
    from fastapi import HTTPException

    user = authenticate(email, password)
    if not user:
        raise HTTPException(status_code=401, detail="Invalid email or password")
    from app.auth.security import create_access_token

    token = create_access_token(user_id=user.id, email=user.email)
    return {
        "access_token": token,
        "token_type": "bearer",
        "user": {"id": user.id, "email": user.email, "display_name": user.display_name},
    }


@router.get("/signup")
@router.post("/signup")
def signup_removed(next: Optional[str] = None):
    """Signup is disabled — redirect to sign in."""
    target = _safe_next(next)
    q = f"?next={target}" if target and target != "/" else ""
    return RedirectResponse(f"/login{q}", status_code=303)


@router.get("/logout")
@router.post("/logout")
def logout(request: Request):
    logout_user(request)
    response = RedirectResponse("/login", status_code=303)
    response.delete_cookie(key=JWT_COOKIE_NAME)
    return response


@router.get("/settings", response_class=HTMLResponse)
def settings_page(
    request: Request,
    welcome: Optional[int] = None,
    focus: Optional[str] = None,
    toast: Optional[str] = None,
    toast_kind: Optional[str] = None,
):
    user = get_current_user(request)
    if not user:
        return RedirectResponse("/login?next=/settings", status_code=303)
    page_toast = unquote(toast) if toast else None
    page_kind = unquote(toast_kind or "info").strip() or "info"
    if welcome and not page_toast:
        page_toast = "Welcome — set your profile and Vidu API key."
        page_kind = "ok"
    # Surface error toasts in the page alert banner as well as the toast host.
    page_error = page_toast if page_kind == "error" and page_toast else None
    return templates.TemplateResponse(
        request,
        "settings.html",
        _settings_ctx(
            request,
            toast=page_toast,
            toast_kind=page_kind,
            error=page_error,
            settings_focus=(focus or "").strip().lower() or None,
        ),
    )


def _settings_redirect(
    *,
    toast: str = "",
    toast_kind: str = "info",
    focus: Optional[str] = None,
    anchor: str = "",
) -> RedirectResponse:
    """POST → Redirect → GET so refresh does not trigger the browser resubmit dialog."""
    q_toast = quote(toast or "", safe="")
    q_kind = quote((toast_kind or "info").strip() or "info", safe="")
    parts = [f"toast={q_toast}", f"toast_kind={q_kind}"]
    focus_key = (focus or "").strip().lower()
    if focus_key:
        parts.append(f"focus={quote(focus_key, safe='')}")
    hash_bit = f"#{anchor.lstrip('#')}" if anchor else ""
    return RedirectResponse(f"/settings?{'&'.join(parts)}{hash_bit}", status_code=303)


def _settings_publishing_redirect(*, toast: str, toast_kind: str = "info") -> RedirectResponse:
    """PRG redirect back to Publishing connections so scroll position is restored."""
    return _settings_redirect(
        toast=toast,
        toast_kind=toast_kind,
        focus="publishing",
        anchor="publishing",
    )


@router.post("/settings/publish/connect/{platform}", response_class=HTMLResponse)
def settings_publish_connect(request: Request, platform: str):
    """Start Instagram OAuth, or point Shopify at its credentials form."""
    user = get_current_user(request)
    if not user:
        return RedirectResponse("/login?next=/settings?focus=publishing#publishing", status_code=303)
    key = str(platform or "").strip().lower()
    if key == "instagram":
        return RedirectResponse("/oauth/instagram/start?next=/settings", status_code=303)
    if key != "shopify":
        return templates.TemplateResponse(
            request,
            "settings.html",
            _settings_ctx(
                request,
                error="Use Connect under YouTube, TikTok or Instagram to sign in.",
                settings_focus="publishing",
            ),
            status_code=400,
        )
    toast = "Use the Shopify / Printify form to save credentials and test the connection."
    return _settings_publishing_redirect(toast=toast, toast_kind="ok")


@router.post("/settings/publish/disconnect/{platform}", response_class=HTMLResponse)
def settings_publish_disconnect(request: Request, platform: str):
    """Clear publishing OAuth / stub connection flags from Settings."""
    from app.publish.tokens import (
        clear_instagram_connection,
        clear_shopify_connection,
        clear_tiktok_tokens,
        clear_youtube_tokens,
    )

    user = get_current_user(request)
    if not user:
        return RedirectResponse("/login?next=/settings?focus=publishing#publishing", status_code=303)
    key = str(platform or "").strip().lower()
    labels = {
        "youtube": "YouTube",
        "tiktok": "TikTok",
        "instagram": "Instagram Reels",
        "shopify": "Shopify",
    }
    if key not in labels:
        return templates.TemplateResponse(
            request,
            "settings.html",
            _settings_ctx(request, error="Unknown platform.", settings_focus="publishing"),
            status_code=400,
        )
    try:
        if key == "youtube":
            clear_youtube_tokens(user_id=user.id)
        elif key == "tiktok":
            clear_tiktok_tokens(user_id=user.id)
        elif key == "instagram":
            clear_instagram_connection(user_id=user.id)
        else:
            from app.merch.pipeline import disconnect_stores

            disconnect_stores()
    except Exception as exc:
        return templates.TemplateResponse(
            request,
            "settings.html",
            _settings_ctx(
                request,
                error=f"{labels[key]} disconnect failed: {exc}",
                settings_focus="publishing",
            ),
            status_code=400,
        )
    return _settings_publishing_redirect(
        toast=f"{labels[key]} disconnected — Connect again when ready.",
        toast_kind="info",
    )


@router.post("/settings/publish/accounts/{account_id}/activate", response_class=HTMLResponse)
def settings_social_account_activate(request: Request, account_id: int):
    from app.publish.account_store import get_account, set_active

    user = get_current_user(request)
    if not user:
        return RedirectResponse("/login?next=/settings?focus=publishing#publishing", status_code=303)
    try:
        target = get_account(int(account_id), user.id)
        if target and target.get("platform") == "instagram" and not (
            target.get("connected") and target.get("access_token")
        ):
            return RedirectResponse("/oauth/instagram/start?next=/settings", status_code=303)
        acct = set_active(int(account_id), user.id)
        if acct and acct.get("platform") == "instagram":
            from app.publish.tokens import _invalidate_social_metrics, set_instagram_connected

            set_instagram_connected(True)
            _invalidate_social_metrics()
        label = (acct or {}).get("username") or (acct or {}).get("account_label") or "account"
        toast = f"Active publishing account set to {label}."
    except Exception as exc:
        return templates.TemplateResponse(
            request,
            "settings.html",
            _settings_ctx(request, error=str(exc), settings_focus="publishing"),
            status_code=400,
        )
    return _settings_publishing_redirect(toast=toast, toast_kind="ok")


@router.post("/settings/publish/accounts/{account_id}/delete", response_class=HTMLResponse)
def settings_social_account_delete(request: Request, account_id: int):
    from app.publish.account_store import delete_account, get_account, list_accounts, set_active

    user = get_current_user(request)
    if not user:
        return RedirectResponse("/login?next=/settings?focus=publishing#publishing", status_code=303)
    try:
        target = get_account(int(account_id), user.id) or {}
        delete_account(int(account_id), user.id)
        if target.get("platform") == "instagram" and target.get("is_active") and target.get("connected"):
            from app.publish.tokens import _invalidate_social_metrics, clear_instagram_connection

            remaining = [
                a for a in list_accounts(user.id, platform="instagram")
                if a.get("connected") and a.get("has_access_token")
            ]
            if remaining:
                set_active(int(remaining[0]["id"]), user.id)
                _invalidate_social_metrics()
            else:
                clear_instagram_connection(user_id=user.id)
        toast = "Social account removed from database."
    except Exception as exc:
        return templates.TemplateResponse(
            request,
            "settings.html",
            _settings_ctx(request, error=str(exc), settings_focus="publishing"),
            status_code=400,
        )
    return _settings_publishing_redirect(toast=toast, toast_kind="info")


@router.post("/settings/profile", response_class=HTMLResponse)
def settings_profile(
    request: Request,
    display_name: str = Form(...),
):
    user = get_current_user(request)
    if not user:
        return RedirectResponse("/login?next=/settings", status_code=303)
    try:
        # The profile email is fixed, so a submitted email value is ignored.
        updated = update_profile(user.id, display_name=display_name)
        request.state.user = updated
        return _settings_redirect(toast="Profile updated.", toast_kind="ok")
    except ValueError as exc:
        return _settings_redirect(toast=str(exc), toast_kind="error")


@router.post("/settings/password", response_class=HTMLResponse)
def settings_password(
    request: Request,
    current_password: str = Form(...),
    new_password: str = Form(...),
    new_password_confirm: str = Form(...),
):
    user = get_current_user(request)
    if not user:
        return RedirectResponse("/login?next=/settings", status_code=303)
    if new_password != new_password_confirm:
        return _settings_redirect(toast="New passwords do not match.", toast_kind="error")
    try:
        change_password(user.id, current_password, new_password)
        return _settings_redirect(toast="Password changed.", toast_kind="ok")
    except ValueError as exc:
        return _settings_redirect(toast=str(exc), toast_kind="error")


@router.post("/settings/vidu", response_class=HTMLResponse)
def settings_vidu(
    request: Request,
    vidu_api_key: str = Form(""),
    clear_vidu_key: Optional[str] = Form(None),
    vidu_email: str = Form(""),
    vidu_model: str = Form(""),
    vidu_reference_model: str = Form(""),
    vidu_resolution: str = Form(""),
):
    user = get_current_user(request)
    if not user:
        return RedirectResponse("/login?next=/settings", status_code=303)

    clear = bool(clear_vidu_key)
    key_arg = None if (not vidu_api_key.strip() and not clear) else vidu_api_key
    update_vidu_settings(
        user.id,
        api_key=key_arg,
        clear_api_key=clear,
        vidu_email=vidu_email,
        model=vidu_model or None,
        reference_model=vidu_reference_model or None,
        resolution=vidu_resolution or None,
    )
    apply_user_credentials_to_config(user.id, force=True)
    msg = "Vidu API key cleared." if clear else "Vidu settings saved securely."
    return _settings_redirect(toast=msg, toast_kind="ok")


@router.post("/settings/openai", response_class=HTMLResponse)
def settings_openai(
    request: Request,
    openai_api_key: str = Form(""),
    clear_openai_key: Optional[str] = Form(None),
    openai_model: Optional[str] = Form(None),
):
    user = get_current_user(request)
    if not user:
        return RedirectResponse("/login?next=/settings", status_code=303)

    clear = bool(clear_openai_key)
    key_arg = None if (not openai_api_key.strip() and not clear) else openai_api_key
    update_openai_settings(
        user.id,
        api_key=key_arg,
        clear_api_key=clear,
        model=(openai_model.strip() if openai_model else None),
    )
    apply_user_credentials_to_config(user.id, force=True)
    msg = "OpenAI API key cleared." if clear else "OpenAI API key saved securely."
    return _settings_redirect(toast=msg, toast_kind="ok")


@router.post("/settings/notifications", response_class=HTMLResponse)
def settings_notifications(
    request: Request,
    telegram_bot_token: str = Form(""),
    telegram_chat_id: str = Form(""),
    telegram_enabled: Optional[str] = Form(None),
    notify_hitl: Optional[str] = Form(None),
    notify_errors: Optional[str] = Form(None),
    notify_published: Optional[str] = Form(None),
):
    user = get_current_user(request)
    if not user:
        return RedirectResponse("/login?next=/settings", status_code=303)

    from app.infra.notifications import merge_telegram_chat_ids, parse_telegram_chat_ids

    settings = get_settings(user.id)
    token_arg = None if not telegram_bot_token.strip() else telegram_bot_token

    # One Chat ID(s) field: blank keeps current; any value is merged into existing chips.
    if not telegram_chat_id.strip():
        chat_id_arg: Optional[str] = None
    else:
        chat_id_arg = merge_telegram_chat_ids(settings.telegram_chat_id, telegram_chat_id)

    update_notification_settings(
        user.id,
        bot_token=token_arg,
        chat_id=chat_id_arg,
        telegram_enabled=bool(telegram_enabled),
        notify_hitl=bool(notify_hitl),
        notify_errors=bool(notify_errors),
        notify_published=bool(notify_published),
    )

    saved = get_settings(user.id)
    n = len(parse_telegram_chat_ids(saved.telegram_chat_id))
    msg = (
        f"Notification preferences saved. Telegram recipients: {n} "
        f"({saved.telegram_chat_id or 'none'})."
    )
    return _settings_redirect(toast=msg, toast_kind="ok", anchor="notifications")


@router.post("/settings/notifications/clear-token", response_class=HTMLResponse)
def settings_notifications_clear_token(request: Request):
    user = get_current_user(request)
    if not user:
        return RedirectResponse("/login?next=/settings", status_code=303)
    update_notification_settings(user.id, clear_bot_token=True)
    return _settings_redirect(
        toast="Telegram bot token cleared.",
        toast_kind="ok",
        anchor="notifications",
    )


@router.post("/settings/notifications/remove-chat-id", response_class=HTMLResponse)
def settings_notifications_remove_chat_id(
    request: Request,
    chat_id: str = Form(""),
):
    user = get_current_user(request)
    if not user:
        return RedirectResponse("/login?next=/settings", status_code=303)

    from app.infra.notifications import parse_telegram_chat_ids

    target = (chat_id or "").strip()
    settings = get_settings(user.id)
    remaining = [cid for cid in parse_telegram_chat_ids(settings.telegram_chat_id) if cid != target]
    update_notification_settings(
        user.id,
        chat_id=", ".join(remaining),
        telegram_enabled=bool(remaining) and settings.telegram_enabled,
    )
    if target and target not in remaining:
        msg = f"Removed Chat ID {target}."
    else:
        msg = "Chat ID not found."
    return _settings_redirect(toast=msg, toast_kind="ok", anchor="notifications")


@router.post("/settings/notifications/test", response_class=HTMLResponse)
def settings_notifications_test(
    request: Request,
    telegram_bot_token: str = Form(""),
    telegram_chat_id: str = Form(""),
):
    user = get_current_user(request)
    if not user:
        return RedirectResponse("/login?next=/settings", status_code=303)

    from app.infra.notifications import merge_telegram_chat_ids, parse_telegram_chat_ids, test_telegram_connection

    settings = get_settings(user.id)
    token = telegram_bot_token.strip() or settings.decrypted_telegram_bot_token() or os.getenv("TELEGRAM_BOT_TOKEN", "")
    # Test against saved recipients, plus any IDs typed in the single Chat ID(s) field.
    chat_id = (
        merge_telegram_chat_ids(settings.telegram_chat_id, telegram_chat_id)
        or os.getenv("TELEGRAM_CHAT_ID", "")
    )

    if not token or not chat_id:
        return _settings_redirect(
            toast="Please enter both Telegram Bot Token and Chat ID before testing.",
            toast_kind="error",
            anchor="notifications",
        )

    ids = parse_telegram_chat_ids(chat_id)
    ok, detail = test_telegram_connection(token, chat_id)
    if ok:
        toast_msg = f"Test push sent ({len(ids)} recipient{'s' if len(ids) != 1 else ''}). {detail}"
        kind = "ok"
    else:
        toast_msg = f"Telegram push failed: {detail}"
        kind = "error"

    return _settings_redirect(toast=toast_msg, toast_kind=kind, anchor="notifications")


@router.post("/settings/notifications/detect-chat-id", response_class=HTMLResponse)
def settings_notifications_detect_chat_id(
    request: Request,
    telegram_bot_token: str = Form(""),
    telegram_chat_id: str = Form(""),
):
    user = get_current_user(request)
    if not user:
        return RedirectResponse("/login?next=/settings", status_code=303)

    from app.infra.notifications import (
        detect_telegram_chat_ids,
        merge_telegram_chat_ids,
        test_telegram_connection,
    )

    settings = get_settings(user.id)
    token = telegram_bot_token.strip() or settings.decrypted_telegram_bot_token() or os.getenv("TELEGRAM_BOT_TOKEN", "")

    if not token:
        return _settings_redirect(
            toast="Telegram Bot Token is required to detect Chat ID.",
            toast_kind="error",
            anchor="notifications",
        )

    detected_ids, senders, err = detect_telegram_chat_ids(token)
    if not detected_ids:
        return _settings_redirect(
            toast=err
            or "No messages yet: open your bot, press Start, then click Detect again.",
            toast_kind="info",
            anchor="notifications",
        )

    merged_chat_ids = merge_telegram_chat_ids(settings.telegram_chat_id, telegram_chat_id)
    for cid in detected_ids:
        merged_chat_ids = merge_telegram_chat_ids(merged_chat_ids, cid)

    update_kwargs = {
        "chat_id": merged_chat_ids,
        "telegram_enabled": True,
    }
    pasted = telegram_bot_token.strip()
    if pasted:
        update_kwargs["bot_token"] = pasted
    update_notification_settings(user.id, **update_kwargs)

    ok, detail = test_telegram_connection(token, merged_chat_ids)
    sender_note = ", ".join(senders[:5]) if senders else "Telegram User"
    toast = (
        f"Recipients saved: {merged_chat_ids}. Detected from bot: {sender_note}. {detail}"
        if ok
        else f"Recipients saved: {merged_chat_ids}, but test push had issues: {detail}"
    )
    return _settings_redirect(
        toast=toast,
        toast_kind="ok" if ok else "error",
        anchor="notifications",
    )

"""Generate docs/SOCIAL_API_ENABLEMENT.pdf for client handoff."""
from pathlib import Path

from reportlab.lib.colors import HexColor, white
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import inch
from reportlab.lib.enums import TA_CENTER, TA_LEFT
from reportlab.platypus import (
    HRFlowable,
    PageBreak,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

OUT = Path(__file__).resolve().parents[1] / "docs" / "SOCIAL_API_ENABLEMENT.pdf"

NAVY = HexColor("#0F172A")
ACCENT = HexColor("#C2410C")
SLATE = HexColor("#334155")
MUTED = HexColor("#64748B")
LIGHT = HexColor("#F8FAFC")
BORDER = HexColor("#E2E8F0")
ROW_ALT = HexColor("#FFF7ED")


def build_styles():
    styles = getSampleStyleSheet()
    styles.add(
        ParagraphStyle(
            name="CoverTitle",
            fontName="Helvetica-Bold",
            fontSize=24,
            leading=30,
            textColor=NAVY,
            alignment=TA_CENTER,
            spaceAfter=6,
        )
    )
    styles.add(
        ParagraphStyle(
            name="CoverSub",
            fontName="Helvetica",
            fontSize=11,
            leading=15,
            textColor=MUTED,
            alignment=TA_CENTER,
            spaceAfter=5,
        )
    )
    styles.add(
        ParagraphStyle(
            name="H1Doc",
            fontName="Helvetica-Bold",
            fontSize=15,
            leading=19,
            textColor=NAVY,
            spaceBefore=14,
            spaceAfter=6,
        )
    )
    styles.add(
        ParagraphStyle(
            name="H2Doc",
            fontName="Helvetica-Bold",
            fontSize=12,
            leading=16,
            textColor=ACCENT,
            spaceBefore=10,
            spaceAfter=5,
        )
    )
    styles.add(
        ParagraphStyle(
            name="H3Doc",
            fontName="Helvetica-Bold",
            fontSize=10.5,
            leading=14,
            textColor=SLATE,
            spaceBefore=7,
            spaceAfter=3,
        )
    )
    styles.add(
        ParagraphStyle(
            name="BodyDoc",
            fontName="Helvetica",
            fontSize=9.5,
            leading=13,
            textColor=SLATE,
            spaceAfter=5,
            alignment=TA_LEFT,
        )
    )
    styles.add(
        ParagraphStyle(
            name="BulletDoc",
            fontName="Helvetica",
            fontSize=9.5,
            leading=12.5,
            textColor=SLATE,
            leftIndent=10,
            spaceAfter=2,
        )
    )
    styles.add(
        ParagraphStyle(
            name="NoteDoc",
            fontName="Helvetica-Oblique",
            fontSize=8.5,
            leading=11.5,
            textColor=MUTED,
            spaceBefore=3,
            spaceAfter=7,
        )
    )
    styles.add(
        ParagraphStyle(
            name="TableCell",
            fontName="Helvetica",
            fontSize=8.5,
            leading=11.5,
            textColor=SLATE,
        )
    )
    styles.add(
        ParagraphStyle(
            name="TableHeader",
            fontName="Helvetica-Bold",
            fontSize=8.5,
            leading=11.5,
            textColor=white,
        )
    )
    styles.add(
        ParagraphStyle(
            name="CheckItem",
            fontName="Helvetica",
            fontSize=9.5,
            leading=12.5,
            textColor=SLATE,
            leftIndent=6,
            spaceAfter=2,
        )
    )
    return styles


def hr():
    return HRFlowable(width="100%", thickness=1, color=BORDER, spaceBefore=3, spaceAfter=8)


def bullet(styles, text):
    return Paragraph(f"• {text}", styles["BulletDoc"])


def check(styles, text):
    return Paragraph(f"☐  {text}", styles["CheckItem"])


def make_table(styles, headers, rows, col_widths=None):
    data = [[Paragraph(h, styles["TableHeader"]) for h in headers]]
    for row in rows:
        data.append([Paragraph(str(c), styles["TableCell"]) for c in row])
    t = Table(data, colWidths=col_widths, repeatRows=1)
    cmds = [
        ("BACKGROUND", (0, 0), (-1, 0), NAVY),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("GRID", (0, 0), (-1, -1), 0.5, BORDER),
        ("LEFTPADDING", (0, 0), (-1, -1), 5),
        ("RIGHTPADDING", (0, 0), (-1, -1), 5),
        ("TOPPADDING", (0, 0), (-1, -1), 4),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
        ("BACKGROUND", (0, 1), (-1, -1), LIGHT),
    ]
    for i in range(1, len(data)):
        if i % 2 == 0:
            cmds.append(("BACKGROUND", (0, i), (-1, i), ROW_ALT))
    t.setStyle(TableStyle(cmds))
    return t


def header_footer(canvas, doc):
    canvas.saveState()
    canvas.setFillColor(NAVY)
    canvas.rect(0, letter[1] - 26, letter[0], 26, fill=1, stroke=0)
    canvas.setFillColor(white)
    canvas.setFont("Helvetica-Bold", 8)
    canvas.drawString(0.7 * inch, letter[1] - 16, "CRASH OUT  ·  Social Publishing API Enablement")
    canvas.setFillColor(MUTED)
    canvas.setFont("Helvetica", 8)
    canvas.drawString(0.7 * inch, 0.42 * inch, "Confidential — client API enablement handoff")
    canvas.drawRightString(letter[0] - 0.7 * inch, 0.42 * inch, f"Page {doc.page}")
    canvas.setStrokeColor(BORDER)
    canvas.setLineWidth(0.5)
    canvas.line(0.7 * inch, 0.55 * inch, letter[0] - 0.7 * inch, 0.55 * inch)
    canvas.restoreState()


def cover_header_footer(canvas, doc):
    canvas.saveState()
    canvas.setFillColor(NAVY)
    canvas.rect(0, letter[1] - 86, letter[0], 86, fill=1, stroke=0)
    canvas.setFillColor(ACCENT)
    canvas.rect(0, letter[1] - 94, letter[0], 8, fill=1, stroke=0)
    canvas.setFillColor(NAVY)
    canvas.rect(0, 0, letter[0], 36, fill=1, stroke=0)
    canvas.setFillColor(white)
    canvas.setFont("Helvetica", 8)
    canvas.drawCentredString(
        letter[0] / 2, 16, "Crash Out Studio  ·  Multi-Agent Adult Satirical Series Pipeline"
    )
    canvas.restoreState()


def main():
    styles = build_styles()
    OUT.parent.mkdir(parents=True, exist_ok=True)
    story = []

    # Cover
    story.append(Spacer(1, 1.45 * inch))
    story.append(Paragraph("CRASH OUT", styles["CoverTitle"]))
    story.append(Paragraph("Social Publishing API Enablement Guide", styles["CoverTitle"]))
    story.append(Spacer(1, 0.1 * inch))
    story.append(hr())
    story.append(Paragraph("YouTube Shorts  ·  TikTok  ·  Instagram Reels", styles["CoverSub"]))
    story.append(
        Paragraph(
            "Client handoff — platform API enablement steps and credentials checklist",
            styles["CoverSub"],
        )
    )
    story.append(Spacer(1, 0.28 * inch))

    cover_box = Table(
        [
            [
                Paragraph(
                    "<b>Purpose</b><br/>Enable platform APIs so approved Crash Out episodes can be "
                    "posted to YouTube Shorts, TikTok, and Instagram Reels after HITL sign-off.",
                    styles["BodyDoc"],
                )
            ]
        ],
        colWidths=[6.5 * inch],
    )
    cover_box.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, -1), LIGHT),
                ("BOX", (0, 0), (-1, -1), 1, BORDER),
                ("LEFTPADDING", (0, 0), (-1, -1), 12),
                ("RIGHTPADDING", (0, 0), (-1, -1), 12),
                ("TOPPADDING", (0, 0), (-1, -1), 10),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 10),
            ]
        )
    )
    story.append(cover_box)
    story.append(PageBreak())

    # Overview
    story.append(Paragraph("1. Overview", styles["H1Doc"]))
    story.append(hr())
    story.append(
        Paragraph(
            "Crash Out publishes vertical 9:16 micro-dramas to three social platforms. Each platform "
            "requires a developer app, OAuth consent by the brand account owner, and specific credentials.",
            styles["BodyDoc"],
        )
    )
    story.append(
        make_table(
            styles,
            ["Platform", "API", "Auth type", "Main credentials"],
            [
                [
                    "YouTube Shorts",
                    "YouTube Data API v3",
                    "OAuth 2.0",
                    "Client ID, Client Secret, Refresh Token",
                ],
                [
                    "TikTok",
                    "Content Posting API (Direct Post)",
                    "OAuth 2.0",
                    "Client Key, Client Secret, Access Token",
                ],
                [
                    "Instagram Reels",
                    "Instagram Graph / Content Publishing",
                    "OAuth / Page token",
                    "App ID, App Secret, Page + IG IDs, Token",
                ],
            ],
            col_widths=[1.35 * inch, 2.05 * inch, 1.15 * inch, 2.15 * inch],
        )
    )
    story.append(Spacer(1, 0.1 * inch))
    story.append(
        Paragraph(
            "Note: An API key alone is not enough for uploads on any of these platforms. "
            "Channel/account owners must authorize the app once so long-lived tokens can be stored.",
            styles["NoteDoc"],
        )
    )

    # YouTube
    story.append(Paragraph("2. YouTube Shorts", styles["H1Doc"]))
    story.append(hr())
    story.append(Paragraph("API needed", styles["H2Doc"]))
    story.append(bullet(styles, "<b>YouTube Data API v3</b>"))
    story.append(
        bullet(styles, "<b>OAuth 2.0</b> — required for uploads (API key alone cannot upload)")
    )
    story.append(Paragraph("Prerequisites", styles["H2Doc"]))
    story.append(
        bullet(styles, "Google account that owns or manages the Crash Out YouTube channel")
    )
    story.append(bullet(styles, "YouTube channel created (and verified if required for uploads)"))
    story.append(Paragraph("Steps to enable", styles["H2Doc"]))
    yt_steps = [
        "Go to Google Cloud Console: https://console.cloud.google.com/",
        "Create a project (e.g. <b>Crash-Out-Publishing</b>) or select an existing one",
        "<b>APIs &amp; Services → Library</b> → search <b>YouTube Data API v3</b> → <b>Enable</b>",
        "<b>APIs &amp; Services → OAuth consent screen</b> — User type: External (unless Workspace-only). "
        "App name: Crash Out Studio. Add support email + developer contact.",
        "Add OAuth scopes: <b>https://www.googleapis.com/auth/youtube.upload</b> "
        "(optional: youtube.readonly). Add the channel owner email as a test user while status is Testing.",
        "<b>APIs &amp; Services → Credentials → Create credentials → OAuth client ID</b>. "
        "Type: Web application (recommended) or Desktop. Add redirect URI provided by the developer.",
        "Copy <b>Client ID</b> and <b>Client Secret</b>.",
        "Channel owner completes one Google consent login so a <b>refresh token</b> can be stored "
        "(access_type=offline, prompt=consent).",
    ]
    for i, step in enumerate(yt_steps, 1):
        story.append(Paragraph(f"<b>{i}.</b> {step}", styles["BodyDoc"]))

    story.append(Paragraph("Credentials to share with developer", styles["H2Doc"]))
    story.append(
        make_table(
            styles,
            ["Item", "Required"],
            [
                ["Google Cloud Client ID", "Yes"],
                ["Google Cloud Client Secret", "Yes"],
                ["YouTube channel URL / Channel ID", "Yes"],
                ["One-time OAuth login by channel owner (or refresh token)", "Yes"],
            ],
            col_widths=[5.0 * inch, 1.4 * inch],
        )
    )
    story.append(Paragraph("Important notes", styles["H2Doc"]))
    story.append(
        bullet(
            styles,
            "There is <b>no separate Shorts API</b>. Vertical 9:16 video (~≤60s) uploaded via "
            "videos.insert becomes a Short.",
        )
    )
    story.append(bullet(styles, "Include <b>#Shorts</b> in the title or description."))
    story.append(
        bullet(
            styles,
            "While the OAuth app is in <b>Testing</b>, refresh tokens can expire (~7 days). "
            "For production, publish the OAuth app (Google verification may be required).",
        )
    )
    story.append(
        bullet(styles, "Daily quota applies — request an increase if posting frequently.")
    )
    story.append(
        Paragraph(
            "Docs: https://developers.google.com/youtube/data/guides/authentication",
            styles["NoteDoc"],
        )
    )

    # TikTok
    story.append(Paragraph("3. TikTok", styles["H1Doc"]))
    story.append(hr())
    story.append(Paragraph("API needed", styles["H2Doc"]))
    story.append(bullet(styles, "<b>TikTok Content Posting API</b>"))
    story.append(
        bullet(
            styles,
            "Prefer <b>Direct Post</b> with scope <b>video.publish</b> "
            "(or video.upload for draft/inbox upload first)",
        )
    )
    story.append(Paragraph("Prerequisites", styles["H2Doc"]))
    story.append(bullet(styles, "TikTok creator account for Crash Out (@handle)"))
    story.append(
        bullet(
            styles,
            "Public website URL + Privacy Policy + Terms of Service URLs (required for app review)",
        )
    )
    story.append(bullet(styles, "Organization on TikTok for Developers recommended"))
    story.append(Paragraph("Steps to enable", styles["H2Doc"]))
    tt_steps = [
        "Create a developer account at https://developers.tiktok.com/",
        "Create/join an <b>Organization</b> for Crash Out",
        "<b>Manage apps → Connect an app</b>",
        "Fill app details (name, description, website, Privacy Policy, Terms of Service)",
        "Add product: <b>Content Posting API</b>",
        "Enable <b>Direct Post</b> (for auto-publish)",
        "Request scopes: <b>video.publish</b> (direct post) and/or <b>video.upload</b> (drafts)",
        "Configure Web/Desktop platform + redirect URI (developer will provide)",
        "<b>Verify URL ownership</b> for website / Privacy / ToS / upload domains",
        "Submit app for <b>TikTok review</b> (often several days to ~2 weeks)",
        "After approval, creator authorizes the app once (OAuth) to obtain "
        "<b>access token + open_id</b>",
    ]
    for i, step in enumerate(tt_steps, 1):
        story.append(Paragraph(f"<b>{i}.</b> {step}", styles["BodyDoc"]))

    story.append(Paragraph("Credentials to share with developer", styles["H2Doc"]))
    story.append(
        make_table(
            styles,
            ["Item", "Required"],
            [
                ["TikTok Client Key", "Yes"],
                ["TikTok Client Secret", "Yes"],
                ["TikTok username / profile URL", "Yes"],
                ["Redirect URI approval", "Yes"],
                ["OAuth access/refresh tokens after creator login", "Yes (after consent)"],
            ],
            col_widths=[5.0 * inch, 1.4 * inch],
        )
    )
    story.append(Paragraph("Important notes", styles["H2Doc"]))
    story.append(
        bullet(
            styles,
            "Until the app passes audit, posts from unaudited clients may be <b>private-only</b>.",
        )
    )
    story.append(
        bullet(
            styles,
            "Sandbox can be used for early testing; Production needs review for live posting.",
        )
    )
    story.append(bullet(styles, "Start TikTok review early — approval can take time."))
    story.append(
        Paragraph(
            "Docs: https://developers.tiktok.com/docs/en/getting-started-create-an-app · "
            "https://developers.tiktok.com/docs/en/content-posting-api-get-started",
            styles["NoteDoc"],
        )
    )

    # Instagram
    story.append(Paragraph("4. Instagram Reels", styles["H1Doc"]))
    story.append(hr())
    story.append(Paragraph("API needed", styles["H2Doc"]))
    story.append(bullet(styles, "<b>Instagram Content Publishing API</b> (Graph API)"))
    story.append(bullet(styles, "Meta app with Instagram publish permissions for Reels"))
    story.append(Paragraph("Prerequisites (critical)", styles["H2Doc"]))
    story.append(
        bullet(
            styles,
            "Instagram account must be <b>Professional</b> (Business or Creator) — not personal",
        )
    )
    story.append(bullet(styles, "Instagram must be <b>connected to a Facebook Page</b>"))
    story.append(
        bullet(styles, "Admin access to that Facebook Page + Instagram professional account")
    )
    story.append(bullet(styles, "Meta Business Manager access recommended"))
    story.append(Paragraph("Steps to enable", styles["H2Doc"]))
    ig_steps = [
        "Convert IG to Professional (if needed): Instagram app → Settings → Account type",
        "Create/connect a <b>Facebook Page</b> to that Instagram account",
        "Go to https://developers.facebook.com/ → <b>Create App</b> (type: Business)",
        "Add products: <b>Instagram</b> (Graph / content publishing) and "
        "<b>Facebook Login for Business</b> (or Instagram Login)",
        "Configure OAuth redirect URIs (developer will provide)",
        "Request permissions — with Facebook Login commonly: <b>instagram_basic</b>, "
        "<b>instagram_content_publish</b>, <b>pages_read_engagement</b>. With Instagram Login: "
        "<b>instagram_business_basic</b>, <b>instagram_business_content_publish</b>.",
        "In App Review, request <b>Advanced Access</b> for publish permissions "
        "(required beyond test users)",
        "Generate / authorize a long-lived token for the Page / IG user with publish rights",
        "Complete <b>Page Publishing Authorization (PPA)</b> if Meta requires it",
    ]
    for i, step in enumerate(ig_steps, 1):
        story.append(Paragraph(f"<b>{i}.</b> {step}", styles["BodyDoc"]))

    story.append(Paragraph("Credentials to share with developer", styles["H2Doc"]))
    story.append(
        make_table(
            styles,
            ["Item", "Required"],
            [
                ["Meta App ID", "Yes"],
                ["Meta App Secret", "Yes"],
                ["Facebook Page ID", "Yes"],
                ["Instagram Professional Account ID (IG_USER_ID)", "Yes"],
                ["Long-lived Page / Instagram access token (or complete OAuth)", "Yes"],
                ["Confirmation IG ↔ Page is linked", "Yes"],
            ],
            col_widths=[5.0 * inch, 1.4 * inch],
        )
    )
    story.append(Paragraph("Important notes", styles["H2Doc"]))
    story.append(
        bullet(
            styles,
            "Reels flow: create media container (media_type=REELS) → wait until processed → "
            "media_publish",
        )
    )
    story.append(
        bullet(
            styles,
            "Video must be reachable by Meta (public URL) or use resumable upload",
        )
    )
    story.append(bullet(styles, "Rate limits apply (container / publish limits per day)"))
    story.append(bullet(styles, "Personal Instagram accounts <b>cannot</b> use this API"))
    story.append(
        Paragraph(
            "Docs: https://developers.facebook.com/documentation/instagram-platform/content-publishing",
            styles["NoteDoc"],
        )
    )

    # Checklist
    story.append(Paragraph("5. What to send the developer (checklist)", styles["H1Doc"]))
    story.append(hr())
    story.append(Paragraph("YouTube", styles["H2Doc"]))
    for item in [
        "Google Cloud Client ID",
        "Client Secret",
        "Channel URL / ID",
        "Willing to do one Google consent login",
    ]:
        story.append(check(styles, item))
    story.append(Paragraph("TikTok", styles["H2Doc"]))
    for item in [
        "Client Key",
        "Client Secret",
        "TikTok @handle",
        "Privacy Policy + Terms of Service + website URLs (live)",
        "Willing to authorize the app after TikTok approves it",
    ]:
        story.append(check(styles, item))
    story.append(Paragraph("Instagram", styles["H2Doc"]))
    for item in [
        "Meta App ID + App Secret",
        "Facebook Page ID",
        "Instagram Professional Account ID",
        "Long-lived token or one OAuth login with admin user",
        "Proof IG is Professional and linked to the Page",
    ]:
        story.append(check(styles, item))
    story.append(Spacer(1, 0.06 * inch))
    story.append(Paragraph("Also useful", styles["H3Doc"]))
    story.append(bullet(styles, "Brand account emails used for each platform"))
    story.append(bullet(styles, "Who has admin rights if 2FA / review is needed"))

    # Status
    story.append(Paragraph("6. Current product status", styles["H1Doc"]))
    story.append(hr())
    story.append(
        Paragraph(
            "In the current Crash Out studio build, Agents 4–5 generate titles, captions, and "
            "distribution packages for YouTube Shorts, TikTok, and Instagram Reels. Live auto-upload "
            "is the next integration once these credentials exist. Enabling the APIs now unblocks "
            "that work.",
            styles["BodyDoc"],
        )
    )
    story.append(Spacer(1, 0.15 * inch))
    story.append(
        Paragraph(
            "Questions or credential handoff: share securely with your Crash Out developer contact.",
            styles["NoteDoc"],
        )
    )

    doc = SimpleDocTemplate(
        str(OUT),
        pagesize=letter,
        leftMargin=0.7 * inch,
        rightMargin=0.7 * inch,
        topMargin=0.65 * inch,
        bottomMargin=0.7 * inch,
        title="Crash Out — Social Publishing API Enablement Guide",
        author="Crash Out Studio",
        subject="YouTube Shorts, TikTok, Instagram Reels API setup for client",
    )
    doc.build(story, onFirstPage=cover_header_footer, onLaterPages=header_footer)
    print(f"Wrote {OUT} ({OUT.stat().st_size} bytes)")


if __name__ == "__main__":
    main()

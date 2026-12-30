(() => {
    const VIDU_PROMPT_SOFT_LIMIT = 2000;

    function updatePromptCharBadge(textarea) {
        if (!textarea || !textarea.matches("[data-live-char-count]")) return;
        const sel = textarea.getAttribute("data-live-char-count");
        const badge = sel ? document.querySelector(sel) : null;
        if (!badge) return;
        const n = (textarea.value || "").length;
        badge.textContent = `${n} chars`;
        badge.classList.toggle("badge-warn", n > VIDU_PROMPT_SOFT_LIMIT);
        badge.classList.toggle("badge-info", n <= VIDU_PROMPT_SOFT_LIMIT);
        badge.title =
            n > VIDU_PROMPT_SOFT_LIMIT
                ? `Over ${VIDU_PROMPT_SOFT_LIMIT} chars — full prompt is still sent as written`
                : `${n} characters`;
    }

    function autosizeConceptField(el) {
        if (!el || !el.matches || !el.matches("textarea.concept-inline")) return;
        el.style.height = "auto";
        el.style.height = `${Math.max(el.scrollHeight, 28)}px`;
    }

    function autosizeAllConceptFields(root) {
        (root || document).querySelectorAll("textarea.concept-inline").forEach(autosizeConceptField);
    }

    function autosizePromptField(el) {
        if (!el || !el.matches || !el.matches("textarea.script-prompt-editor, #scene-prompt-textarea")) return;
        const card = document.getElementById("vidu-prompt-card");
        if (card && card.classList.contains("is-fullscreen")) {
            el.style.height = "";
            return;
        }
        el.style.height = "auto";
        el.style.height = `${Math.max(el.scrollHeight, 120)}px`;
    }

    function autosizeAllPromptFields(root) {
        (root || document).querySelectorAll("textarea.script-prompt-editor, #scene-prompt-textarea").forEach(autosizePromptField);
    }

    window.autoResizePrompt = autosizePromptField;

    window.togglePromptFullscreen = function() {
        const card = document.getElementById("vidu-prompt-card");
        const btnText = document.getElementById("prompt-fullscreen-text");
        const btnIcon = document.getElementById("prompt-fullscreen-icon");
        const textarea = document.getElementById("scene-prompt-textarea");
        if (!card) return;
        
        const isFull = card.classList.toggle("is-fullscreen");
        if (isFull) {
            document.body.style.overflow = "hidden";
            if (btnText) btnText.textContent = "Exit Fullscreen";
            if (btnIcon) btnIcon.textContent = "✕";
            if (textarea) {
                textarea.style.height = "";
                textarea.style.overflowY = "auto";
                textarea.focus();
            }
        } else {
            document.body.style.overflow = "";
            if (btnText) btnText.textContent = "Fullscreen";
            if (btnIcon) btnIcon.textContent = "⛶";
            if (textarea) {
                textarea.style.overflowY = "hidden";
                autosizePromptField(textarea);
            }
        }
    };

    document.addEventListener("keydown", (e) => {
        if (e.key === "Escape") {
            const card = document.getElementById("vidu-prompt-card");
            if (card && card.classList.contains("is-fullscreen")) {
                window.togglePromptFullscreen();
            }
        }
    });

    document.addEventListener("input", (event) => {
        const el = event.target;
        if (el && el.matches && el.matches("textarea[data-live-char-count]")) {
            updatePromptCharBadge(el);
            const status = document.getElementById("script-save-status");
            if (status) status.textContent = "";
        }
        if (el && el.matches && el.matches("textarea.concept-inline")) {
            autosizeConceptField(el);
        }
        if (el && el.matches && el.matches("textarea.script-prompt-editor, #scene-prompt-textarea")) {
            autosizePromptField(el);
        }
    });

    document.body.addEventListener("htmx:afterSwap", () => {
        autosizeAllConceptFields(document);
        autosizeAllPromptFields(document);
    });

    window.addEventListener("resize", () => {
        autosizeAllPromptFields(document);
    });

    if (document.readyState === "loading") {
        document.addEventListener("DOMContentLoaded", () => {
            autosizeAllConceptFields(document);
            autosizeAllPromptFields(document);
            autosizeAllTitleFields(document);
        });
    } else {
        autosizeAllConceptFields(document);
        autosizeAllPromptFields(document);
        autosizeAllTitleFields(document);
    }

    let pendingConfirm = null;

    function setConfirmChrome({ title, message, confirmLabel, kind }) {
        const dialog = document.getElementById("app-confirm-dialog");
        const titleEl = document.getElementById("app-confirm-title");
        const messageEl = document.getElementById("app-confirm-message");
        const okBtn = document.getElementById("app-confirm-ok");
        const iconWrap = document.getElementById("app-confirm-icon");
        const iconDanger = document.getElementById("app-confirm-icon-danger");
        const iconWarn = document.getElementById("app-confirm-icon-warn");
        const iconAction = document.getElementById("app-confirm-icon-action");
        if (!dialog || !titleEl || !messageEl || !okBtn) return null;

        const mode = kind === "warn" || kind === "action" ? kind : "danger";
        dialog.setAttribute("data-kind", mode);
        titleEl.textContent = title || "Please confirm";
        messageEl.textContent = message || "Are you sure you want to continue?";
        okBtn.textContent = confirmLabel || "OK";

        if (iconWrap) {
            iconWrap.classList.toggle("app-confirm-icon-warn", mode === "warn");
            iconWrap.classList.toggle("app-confirm-icon-action", mode === "action");
            iconWrap.classList.toggle("app-confirm-icon-danger", mode === "danger");
        }
        // Visibility is CSS-driven via dialog[data-kind]; keep DOM attrs in sync too.
        if (iconDanger) {
            iconDanger.hidden = mode !== "danger";
            iconDanger.setAttribute("aria-hidden", mode === "danger" ? "false" : "true");
        }
        if (iconWarn) {
            iconWarn.hidden = mode !== "warn";
            iconWarn.setAttribute("aria-hidden", mode === "warn" ? "false" : "true");
        }
        if (iconAction) {
            iconAction.hidden = mode !== "action";
            iconAction.setAttribute("aria-hidden", mode === "action" ? "false" : "true");
        }
        return dialog;
    }

    function openAppConfirm({ title, message, confirmLabel, kind, action }) {
        const dialog = setConfirmChrome({ title, message, confirmLabel, kind });
        if (!dialog) return;
        pendingConfirm = action || null;
        if (typeof dialog.showModal === "function") {
            dialog.showModal();
        } else {
            dialog.setAttribute("open", "open");
        }
    }

    function openDeleteConfirm(url, title) {
        const label = (title || "this video").trim() || "this video";
        openAppConfirm({
            title: "Delete Episode?",
            message: `Delete “${label}” from the queue? This cannot be undone.`,
            confirmLabel: "OK",
            kind: "danger",
            action: { type: "delete", url },
        });
    }

    function closeAppConfirm() {
        const dialog = document.getElementById("app-confirm-dialog");
        if (!dialog) return;
        if (typeof dialog.close === "function") {
            dialog.close("cancel");
        } else {
            dialog.removeAttribute("open");
            pendingConfirm = null;
        }
    }

    function closeDeleteConfirm() {
        closeAppConfirm();
    }

    // Public API for Settings and other pages (avoid native confirm/alert).
    window.openAppConfirm = openAppConfirm;
    window.closeAppConfirm = closeAppConfirm;
    window.openDeleteConfirm = openDeleteConfirm;
    window.closeDeleteConfirm = closeDeleteConfirm;

    function autosizeTitleField(el) {
        if (!el || !el.matches || !el.matches("textarea[data-autosize-title], textarea.merch-punchline-input")) {
            return;
        }
        el.style.height = "auto";
        el.style.height = `${Math.max(el.scrollHeight, 24)}px`;
    }

    function autosizeAllTitleFields(root) {
        (root || document)
            .querySelectorAll("textarea[data-autosize-title], textarea.merch-punchline-input")
            .forEach(autosizeTitleField);
    }

    function finishEpisodeRename(input, { submit }) {
        if (!input || input.readOnly) return;
        const form = input.closest("[data-ep-rename-form]");
        const original = input.getAttribute("data-original") || "";
        const next = (input.value || "").trim();
        input.classList.remove("is-editing");
        input.readOnly = true;
        if (!next) {
            input.value = original;
            autosizeTitleField(input);
            return;
        }
        if (submit && next !== original && form) {
            if (form.hasAttribute("hx-post") && typeof htmx !== "undefined") {
                htmx.trigger(form, "submit");
            } else {
                form.submit();
            }
            return;
        }
        if (next !== original) {
            input.value = next;
        } else {
            input.value = original;
        }
        autosizeTitleField(input);
    }

    document.addEventListener("click", (event) => {
        const renameBtn = event.target.closest("[data-ep-rename]");
        if (renameBtn) {
            event.preventDefault();
            event.stopPropagation();
            const form = renameBtn.closest("[data-ep-rename-form]");
            const input = form && form.querySelector(".ep-title-input");
            if (!input) return;
            input.readOnly = false;
            input.classList.add("is-editing");
            autosizeTitleField(input);
            input.focus();
            input.select();
            return;
        }

        const deleteBtn = event.target.closest("[data-confirm-delete]");
        if (deleteBtn) {
            event.preventDefault();
            event.stopPropagation();
            openDeleteConfirm(
                deleteBtn.getAttribute("data-delete-url") || "",
                deleteBtn.getAttribute("data-delete-title") || ""
            );
            return;
        }

        const manualDeleteBtn = event.target.closest("[data-delete-manual-signal]");
        if (manualDeleteBtn) {
            event.preventDefault();
            event.stopPropagation();
            const signalId = manualDeleteBtn.getAttribute("data-delete-manual-signal") || "";
            const title = (manualDeleteBtn.getAttribute("data-delete-title") || "this topic").trim() || "this topic";
            openAppConfirm({
                title: "Delete topic?",
                message: `Delete “${title}” from Manual / Suggestions?`,
                confirmLabel: "Confirm",
                kind: "danger",
                action: {
                    type: "callback",
                    run: () => {
                        if (!signalId || typeof htmx === "undefined") return;
                        htmx.ajax("POST", `/ui/agent0/signals/${encodeURIComponent(signalId)}/delete`, {
                            target: "#research-root",
                            swap: "outerHTML",
                            indicator: "#busy",
                        });
                    },
                },
            });
            return;
        }

        const suggestionBtn = event.target.closest("[data-delete-suggestion], [data-reject-suggestion]");
        if (suggestionBtn) {
            event.preventDefault();
            const rejecting = suggestionBtn.hasAttribute("data-reject-suggestion");
            const url = suggestionBtn.getAttribute("data-action-url");
            const from = suggestionBtn.getAttribute(
                rejecting ? "data-reject-suggestion" : "data-delete-suggestion",
            ) || "this visitor";
            openAppConfirm({
                title: rejecting ? "Reject Suggestion?" : "Delete Suggestion?",
                message: rejecting
                    ? `Reject the suggestion from “${from}”? Its status will change to Rejected.`
                    : `Delete the suggestion from “${from}”? This cannot be undone.`,
                confirmLabel: rejecting ? "Reject" : "Delete",
                kind: rejecting ? "warn" : "danger",
                action: {
                    type: "callback",
                    run: () => {
                        htmx.ajax("POST", url, {
                            target: "#suggestions-panel",
                            swap: "outerHTML",
                            indicator: "#busy",
                        });
                    },
                },
            });
            return;
        }

        const viewPitchBtn = event.target.closest("[data-open-suggestion-pitch]");
        if (viewPitchBtn) {
            event.preventDefault();
            window.openPitchModalFrom(viewPitchBtn.getAttribute("data-open-suggestion-pitch"));
            return;
        }

        const approveBtn = event.target.closest("[data-suggestion-approve]");
        if (approveBtn) {
            event.preventDefault();
            const signalId = approveBtn.getAttribute("data-suggestion-approve");
            // Sent from <body>: the popup is removed as soon as the request starts.
            const approve = () => {
                htmx.ajax("POST", "/ui/agent0/approve-pitch", {
                    values: { signal_id: signalId },
                    target: "#suggestions-panel",
                    swap: "outerHTML",
                    indicator: "#busy",
                });
            };
            if (!approveBtn.dataset.sensitive) {
                approve();
                return;
            }
            openAppConfirm({
                title: "Sensitive Pitch",
                message: "This pitch is flagged SENSITIVE_REVIEW (brand-safety / violence / tragedy). Approve for scripting anyway?",
                confirmLabel: "Approve",
                kind: "warn",
                action: { type: "callback", run: approve },
            });
            return;
        }

        const seekBtn = event.target.closest("[data-seek]");
        if (!seekBtn) return;
        const player = document.getElementById("main-video-player");
        if (!player || !player.src) return;
        const seconds = Number(seekBtn.getAttribute("data-seek") || 0);
        player.currentTime = seconds;
        player.play().catch(() => {});
        document.querySelectorAll(".timeline-scene-chip").forEach((chip) => {
            chip.classList.toggle("active", chip === seekBtn);
        });
    });

    const confirmDialog = document.getElementById("app-confirm-dialog");
    if (confirmDialog) {
        confirmDialog.addEventListener("close", () => {
            const action = pendingConfirm;
            const confirmed = confirmDialog.returnValue === "confirm";
            pendingConfirm = null;
            if (!confirmed || !action) return;
            if (action.type === "delete") {
                if (!action.url || typeof htmx === "undefined") return;
                htmx.ajax("POST", action.url, {
                    target: "#workspace",
                    swap: "outerHTML",
                    indicator: "#busy",
                });
                return;
            }
            if (action.type === "htmx" && typeof action.issueRequest === "function") {
                action.issueRequest(true);
                return;
            }
            if (action.type === "callback" && typeof action.run === "function") {
                action.run();
            }
        });

        confirmDialog.addEventListener("click", (event) => {
            if (event.target === confirmDialog) {
                closeAppConfirm();
            }
        });
    }

    // A page restored from the back/forward cache skips the server, so reload it
    // and let the server send a signed-out visitor to the sign-in page.
    window.addEventListener("pageshow", (event) => {
        if (event.persisted) {
            window.location.reload();
        }
    });

    // Ask for confirmation before the Sign out link logs the user out.
    document.addEventListener("click", (event) => {
        const link = event.target.closest && event.target.closest("a[data-signout-confirm]");
        if (!link) return;
        event.preventDefault();
        const logoutUrl = link.getAttribute("href") || "/logout";
        openAppConfirm({
            title: "Sign out?",
            message: "Are you sure you want to sign out of Crash Out?",
            confirmLabel: "Confirm",
            kind: "warn",
            action: {
                type: "callback",
                run: () => {
                    window.location.href = logoutUrl;
                },
            },
        });
    });

    // Replace native browser confirm() from hx-confirm with themed in-app dialog.
    document.body.addEventListener("htmx:confirm", (evt) => {
        const question = String((evt.detail && evt.detail.question) || "").trim();
        if (!question) return;
        evt.preventDefault();
        const isSensitive = /SENSITIVE_REVIEW/i.test(question);
        const isGenerate = /\b(generate|regenerate)\b/i.test(question);
        let kind = "danger";
        let title = "Please confirm";
        let confirmLabel = "OK";
        if (isSensitive) {
            kind = "warn";
            title = "Sensitive topic review";
            confirmLabel = "Approve anyway";
        } else if (isGenerate) {
            kind = "action";
            title = /regenerate/i.test(question) ? "Regenerate clip?" : "Generate clip?";
            confirmLabel = /regenerate/i.test(question) ? "Regenerate" : "Generate";
        }
        const source = evt.detail && evt.detail.elt;
        title = (source && source.getAttribute("data-confirm-title")) || title;
        kind = (source && source.getAttribute("data-confirm-kind")) || kind;
        confirmLabel = (source && source.getAttribute("data-confirm-label")) || confirmLabel;
        openAppConfirm({
            title,
            message: question,
            confirmLabel,
            kind,
            action: {
                type: "htmx",
                issueRequest: evt.detail && evt.detail.issueRequest,
            },
        });
    });

    document.addEventListener("input", (event) => {
        const el = event.target;
        if (el && el.matches && el.matches("textarea[data-autosize-title], textarea.merch-punchline-input")) {
            autosizeTitleField(el);
        }
    });

    document.addEventListener("keydown", (event) => {
        const input = event.target;
        if (!input || !input.matches || !input.matches(".ep-title-input.is-editing")) return;
        if (event.key === "Enter" && !event.shiftKey) {
            event.preventDefault();
            finishEpisodeRename(input, { submit: true });
        } else if (event.key === "Escape") {
            event.preventDefault();
            input.value = input.getAttribute("data-original") || "";
            finishEpisodeRename(input, { submit: false });
        }
    });

    document.addEventListener(
        "blur",
        (event) => {
            const input = event.target;
            if (!input || !input.matches || !input.matches(".ep-title-input.is-editing")) return;
            finishEpisodeRename(input, { submit: true });
        },
        true
    );

    document.body.addEventListener("htmx:afterSwap", () => {
        autosizeAllTitleFields(document);
        document.querySelectorAll("textarea[data-live-char-count]").forEach(updatePromptCharBadge);
        // OOB ephemeral #toast only — sticky pitch/script slots are managed separately.
        if (typeof window.prepareVisibleToasts === "function") window.prepareVisibleToasts();
        if (typeof restoreAllStickyToasts === "function") restoreAllStickyToasts();

        const player = document.getElementById("main-video-player");
        if (player && !player._hasTimelineListener) {
            player._hasTimelineListener = true;
            player.addEventListener("timeupdate", () => {
                const chips = Array.from(document.querySelectorAll(".timeline-scene-chip"));
                const bounds = chips.map((chip) => Number(chip.getAttribute("data-seek") || 0));
                bounds.push(Number.POSITIVE_INFINITY);
                const cur = player.currentTime;
                chips.forEach((chip, idx) => {
                    const start = bounds[idx];
                    const end = bounds[idx + 1];
                    chip.classList.toggle("active", cur >= start && cur < end);
                });
            });
        }
    });

    // Mobile / Narrow Sidebar Toggle (Hamburger menu)
    function setupSidebarToggle() {
        const toggleBtn = document.getElementById("sidebar-toggle");
        const sidebar = document.getElementById("site-sidebar");
        const backdrop = document.getElementById("sidebar-backdrop");

        if (!toggleBtn || !sidebar) return;

        function closeSidebar() {
            sidebar.classList.remove("sidebar-open");
            if (backdrop) backdrop.classList.remove("show");
            toggleBtn.setAttribute("aria-expanded", "false");
        }

        function openSidebar() {
            sidebar.classList.add("sidebar-open");
            if (backdrop) backdrop.classList.add("show");
            toggleBtn.setAttribute("aria-expanded", "true");
        }

        toggleBtn.addEventListener("click", (e) => {
            e.stopPropagation();
            if (sidebar.classList.contains("sidebar-open")) {
                closeSidebar();
            } else {
                openSidebar();
            }
        });

        if (backdrop) {
            backdrop.addEventListener("click", closeSidebar);
        }

        document.addEventListener("keydown", (e) => {
            if (e.key === "Escape" && sidebar.classList.contains("sidebar-open")) {
                closeSidebar();
            }
        });

        // Close menu when clicking nav links on narrow screens
        sidebar.querySelectorAll(".nav-link").forEach((link) => {
            link.addEventListener("click", () => {
                // Abort in-flight HTMX (e.g. Agent M retry) so nav never sticks on the busy bar.
                try {
                    if (window.htmx && typeof window.htmx.ajax === "function") {
                        document.querySelectorAll(".htmx-request").forEach((el) => {
                            try { window.htmx.trigger(el, "htmx:abort"); } catch (_) { /* ignore */ }
                        });
                    }
                } catch (_) { /* ignore */ }
                const busy = document.getElementById("busy");
                if (busy) busy.classList.remove("htmx-request");
                if (window.innerWidth <= 980) {
                    closeSidebar();
                }
            });
        });
    }

    // Global: clear busy indicator if an HTMX request errors / aborts / times out.
    document.body.addEventListener("htmx:sendError", () => {
        const busy = document.getElementById("busy");
        if (busy) busy.classList.remove("htmx-request");
    });
    document.body.addEventListener("htmx:responseError", () => {
        const busy = document.getElementById("busy");
        if (busy) busy.classList.remove("htmx-request");
    });
    document.body.addEventListener("htmx:timeout", () => {
        const busy = document.getElementById("busy");
        if (busy) busy.classList.remove("htmx-request");
    });
    window.addEventListener("pagehide", () => {
        const busy = document.getElementById("busy");
        if (busy) busy.classList.remove("htmx-request");
    });

    if (document.readyState === "loading") {
        document.addEventListener("DOMContentLoaded", setupSidebarToggle);
    } else {
        setupSidebarToggle();
    }

    const isDashboardMetricsRequest = (evt) => {
        const elt = evt.detail && evt.detail.elt;
        return !!(elt && (elt.id === "dashboard-channel-metrics" || (elt.closest && elt.closest("#dashboard-channel-metrics"))));
    };

    document.body.addEventListener("htmx:responseError", (evt) => {
        if (isDashboardMetricsRequest(evt)) return;
        if (window.showInAppToast) {
            window.showInAppToast("Request failed. Try again.", "error", 4000);
        }
    });

    document.body.addEventListener("htmx:sendError", (evt) => {
        if (isDashboardMetricsRequest(evt)) return;
        if (window.showInAppToast) {
            window.showInAppToast("Network error. Could not reach the server.", "error", 4000);
        }
    });

    // Multi-toast stack: sticky job alerts (pitch + script) sit side-by-side in #toast-host.
    window.__stickyToasts = window.__stickyToasts || {};
    window.__toastTimers = window.__toastTimers || {};
    window.__scriptToastMessage = window.__scriptToastMessage || "";

    function getToastHost() {
        let host = document.getElementById("toast-host");
        if (!host) {
            host = document.createElement("div");
            host.id = "toast-host";
            document.body.appendChild(host);
        }
        return host;
    }

    function syncToastHostLayout() {
        const host = document.getElementById("toast-host");
        if (!host) return;
        const visible = host.querySelectorAll(".toast.show:not([hidden])").length;
        host.classList.toggle("is-multi", visible >= 2);
    }

    function toastSlotId(key) {
        const k = String(key || "ephemeral");
        return k === "ephemeral" ? "toast" : `toast-${k}`;
    }

    function getOrCreateToastSlot(key) {
        const host = getToastHost();
        const id = toastSlotId(key);
        let el = document.getElementById(id);
        if (el) return el;
        el = document.createElement("div");
        el.id = id;
        el.className = "toast";
        el.hidden = true;
        el.setAttribute("role", "status");
        el.setAttribute("data-toast-key", String(key || "ephemeral"));
        // Keep ephemeral #toast first; sticky slots append after it.
        if (id === "toast") {
            host.insertBefore(el, host.firstChild);
        } else {
            host.appendChild(el);
        }
        return el;
    }

    function hideToastSlot(key) {
        const el = document.getElementById(toastSlotId(key));
        if (!el) return;
        el.classList.remove("show");
        el.hidden = true;
        if (window.__toastTimers && window.__toastTimers[key]) {
            window.clearTimeout(window.__toastTimers[key]);
            delete window.__toastTimers[key];
        }
        syncToastHostLayout();
    }

    const TOAST_AUTO_HIDE_MS = 60000;
    const TOAST_RESHOW_DELAY_MS = 12000;

    function toastSnoozed(key) {
        const until = Number((window.__toastSnoozeUntil || {})[String(key || "")] || 0);
        return until > Date.now();
    }

    function clearToastSnooze(key) {
        const slotKey = String(key || "");
        if (window.__toastSnoozeUntil) delete window.__toastSnoozeUntil[slotKey];
        if (window.__toastSnoozeTimers && window.__toastSnoozeTimers[slotKey]) {
            window.clearTimeout(window.__toastSnoozeTimers[slotKey]);
            delete window.__toastSnoozeTimers[slotKey];
        }
    }

    function snoozeStickyToast(key) {
        const slotKey = String(key || "");
        if (slotKey !== "script" && slotKey !== "pitch") return;
        window.__toastSnoozeUntil = window.__toastSnoozeUntil || {};
        window.__toastSnoozeUntil[slotKey] = Date.now() + TOAST_RESHOW_DELAY_MS;
        window.__toastSnoozeTimers = window.__toastSnoozeTimers || {};
        if (window.__toastSnoozeTimers[slotKey]) {
            window.clearTimeout(window.__toastSnoozeTimers[slotKey]);
        }
        window.__toastSnoozeTimers[slotKey] = window.setTimeout(() => {
            delete window.__toastSnoozeUntil[slotKey];
            delete window.__toastSnoozeTimers[slotKey];
            const sticky = (window.__stickyToasts || {})[slotKey];
            if (slotKey === "script" && window.__scriptBusy) {
                const msg = String((sticky && sticky.message) || window.__scriptToastMessage || "").trim();
                if (msg) paintToastSlot("script", msg, (sticky && sticky.kind) || "info");
                return;
            }
            if (slotKey === "pitch" && sticky && sticky.message) {
                paintToastSlot("pitch", sticky.message, sticky.kind || "info");
            }
        }, TOAST_RESHOW_DELAY_MS);
    }

    function toastMessageText(el) {
        const message = el.querySelector(".toast-message");
        return String((message ? message.textContent : el.textContent) || "").trim();
    }

    function ensureToastCloseButton(el) {
        if (!el || el.querySelector(".toast-close")) return;
        if (!el.querySelector(".toast-message")) {
            const message = document.createElement("span");
            message.className = "toast-message";
            while (el.firstChild) message.appendChild(el.firstChild);
            el.appendChild(message);
        }
        const button = document.createElement("button");
        button.type = "button";
        button.className = "toast-close";
        button.setAttribute("aria-label", "Dismiss alert");
        button.title = "Dismiss";
        button.textContent = "\u00d7";
        el.appendChild(button);
    }

    function scheduleToastAutoHide(key) {
        const slotKey = String(key || "ephemeral");
        const el = document.getElementById(toastSlotId(slotKey));
        if (!el || el.hidden || !el.classList.contains("show")) return;
        ensureToastCloseButton(el);

        const message = toastMessageText(el);
        window.__toastLifetimes = window.__toastLifetimes || {};
        const lifetime = window.__toastLifetimes[slotKey];
        let shownAt = lifetime && lifetime.message === message ? lifetime.shownAt : 0;
        if (!shownAt) {
            shownAt = Date.now();
            window.__toastLifetimes[slotKey] = { message, shownAt };
        }
        el.setAttribute("data-toast-shown-at", String(shownAt));
        el.setAttribute("data-toast-message", message);

        window.__toastTimers = window.__toastTimers || {};
        if (window.__toastTimers[slotKey]) {
            window.clearTimeout(window.__toastTimers[slotKey]);
        }
        const remaining = Math.max(0, TOAST_AUTO_HIDE_MS - (Date.now() - shownAt));
        window.__toastTimers[slotKey] = window.setTimeout(() => {
            dismissToastSlot(slotKey);
        }, remaining);
    }

    function dismissToastSlot(key) {
        const slotKey = String(key || "ephemeral");
        const stickyJob = slotKey === "script" || slotKey === "pitch";
        if (stickyJob) {
            // Keep the job message, but wait before the poller can show it again.
            snoozeStickyToast(slotKey);
        } else if (window.__stickyToasts && window.__stickyToasts[slotKey]) {
            delete window.__stickyToasts[slotKey];
        }
        if (!stickyJob && slotKey === "script") window.__scriptToastMessage = "";
        hideToastSlot(slotKey);
        if (window.__toastLifetimes) delete window.__toastLifetimes[slotKey];
        const el = document.getElementById(toastSlotId(slotKey));
        if (el) {
            el.removeAttribute("data-toast-shown-at");
            el.removeAttribute("data-toast-message");
        }
    }

    window.prepareVisibleToasts = function () {
        const host = document.getElementById("toast-host");
        if (!host) return;
        host.querySelectorAll(".toast.show:not([hidden])").forEach((el) => {
            const key = el.getAttribute("data-toast-key") || (el.id === "toast" ? "ephemeral" : el.id.replace(/^toast-/, ""));
            scheduleToastAutoHide(key);
        });
        syncToastHostLayout();
    };

    function paintToastSlot(key, message, kind) {
        const el = getOrCreateToastSlot(key);
        const text = String(message || "");
        el.hidden = false;
        el.className = `toast toast-${kind || "info"} show`;
        el.textContent = "";
        const messageEl = document.createElement("span");
        messageEl.className = "toast-message";
        messageEl.textContent = text;
        el.appendChild(messageEl);
        ensureToastCloseButton(el);
        el.setAttribute("data-toast-key", String(key || "ephemeral"));
        scheduleToastAutoHide(key);
        syncToastHostLayout();
        return el;
    }

    function restoreAllStickyToasts() {
        const stickies = window.__stickyToasts || {};
        let any = false;
        Object.keys(stickies).forEach((key) => {
            const sticky = stickies[key];
            if (!sticky || !sticky.message) return;
            if (toastSnoozed(key)) return;
            if (key === "script" && !window.__scriptBusy) return;
            paintToastSlot(key, sticky.message, sticky.kind || "info");
            any = true;
        });
        // Backward-compat: script busy flag without sticky map entry.
        if (
            window.__scriptBusy &&
            window.__scriptToastMessage &&
            !toastSnoozed("script") &&
            !(stickies.script && stickies.script.message)
        ) {
            paintToastSlot("script", window.__scriptToastMessage, "info");
            any = true;
        }
        syncToastHostLayout();
        return any;
    }

    function restoreStickyScriptToast() {
        return restoreAllStickyToasts();
    }

    // Global helper to trigger in-app toast alerts (supports concurrent sticky slots).
    window.showInAppToast = function(message, kind = "info", duration = 4000, opts) {
        const options = opts || {};
        const stickyKey = String(options.stickyKey || "");
        const text = String(message || "");
        const slotKey = stickyKey || "ephemeral";

        if (stickyKey) {
            window.__stickyToasts = window.__stickyToasts || {};
            window.__stickyToasts[stickyKey] = { message: text, kind: kind || "info" };
            if (stickyKey === "script") {
                window.__scriptToastMessage = text;
            }
            if (toastSnoozed(stickyKey)) return;
        }

        window.__toastTimers = window.__toastTimers || {};
        if (window.__toastTimers[slotKey]) {
            window.clearTimeout(window.__toastTimers[slotKey]);
            delete window.__toastTimers[slotKey];
        }

        paintToastSlot(slotKey, text, kind);
        // Every bottom-right alert stays for 60 seconds unless dismissed with its close button.
        scheduleToastAutoHide(slotKey);
    };

    document.addEventListener("click", (event) => {
        const close = event.target && event.target.closest ? event.target.closest(".toast-close") : null;
        if (close) {
            const toast = close.closest(".toast");
            if (!toast) return;
            event.preventDefault();
            const key = toast.getAttribute("data-toast-key") || (toast.id === "toast" ? "ephemeral" : toast.id.replace(/^toast-/, ""));
            dismissToastSlot(key);
        }
    });

    // Background responses can include an empty out-of-band toast. Keep a visible
    // alert on screen until its 60-second timer ends or the user closes it.
    document.body.addEventListener("htmx:oobBeforeSwap", (event) => {
        const incoming = event.detail && event.detail.target;
        if (!incoming || incoming.id !== "toast") return;
        const current = document.getElementById("toast");
        const incomingHasMessage = Boolean(toastMessageText(incoming)) && !incoming.hidden && incoming.classList.contains("show");
        const currentVisible = current && !current.hidden && current.classList.contains("show") && Boolean(toastMessageText(current));
        if (currentVisible && !incomingHasMessage) {
            event.preventDefault();
        }
    });

    if (document.readyState === "loading") {
        document.addEventListener("DOMContentLoaded", () => window.prepareVisibleToasts());
    } else {
        window.prepareVisibleToasts();
    }

    window.clearStickyToast = function(stickyKey) {
        const key = String(stickyKey || "");
        if (!key) return;
        clearToastSnooze(key);
        if (window.__stickyToasts) delete window.__stickyToasts[key];
        if (key === "script") window.__scriptToastMessage = "";
        hideToastSlot(key);
        restoreAllStickyToasts();
    };

    // HTMX can move between Trend Research and the studio without a page load.
    function syncStudioNav() {
        const path = window.location.pathname;
        if (path === "/studio") {
            const studioLink = document.querySelector('.site-nav [data-nav="studio"]');
            if (studioLink) studioLink.setAttribute("href", path + window.location.search);
        }
        if (path !== "/studio" && path !== "/trend-research") return;
        const current = path === "/studio" ? "studio" : "research";
        document.querySelectorAll(".site-nav [data-nav]").forEach((link) => {
            link.classList.toggle("active", link.getAttribute("data-nav") === current);
        });
    }
    document.body.addEventListener("htmx:afterSettle", syncStudioNav);
    document.body.addEventListener("htmx:pushedIntoHistory", syncStudioNav);
    document.body.addEventListener("htmx:historyRestore", syncStudioNav);
    window.addEventListener("popstate", syncStudioNav);

    // Trend Research: both cards fill the rest of the screen and scroll inside.
    function fitResearchCards() {
        const root = document.getElementById("research-root");
        if (!root) return;
        if (window.matchMedia("(max-width: 980px)").matches) {
            root.style.height = "";
            return;
        }
        const box = root.getBoundingClientRect();
        const body = root.closest(".app-content-body");
        const below = body ? body.getBoundingClientRect().bottom - box.bottom : 16;
        const free = window.innerHeight - (box.top + window.scrollY) - below;
        root.style.height = `${Math.max(380, Math.floor(free))}px`;
    }
    fitResearchCards();
    window.addEventListener("load", fitResearchCards);
    window.addEventListener("resize", fitResearchCards);
    document.body.addEventListener("htmx:afterSwap", fitResearchCards);
    document.body.addEventListener("htmx:afterSettle", fitResearchCards);
    document.body.addEventListener("htmx:historyRestore", fitResearchCards);

    // Opening a signal remounts #research-root — keep window + list scroll put.
    window.__researchScrollLock = null;
    function captureResearchScroll() {
        const list = document.querySelector("#research-root .research-signal-list");
        window.__researchScrollLock = {
            windowY: window.scrollY || window.pageYOffset || 0,
            listTop: list ? list.scrollTop : 0,
        };
    }
    function restoreResearchScroll(clear) {
        const lock = window.__researchScrollLock;
        if (!lock) return;
        const list = document.querySelector("#research-root .research-signal-list");
        if (list) list.scrollTop = lock.listTop;
        window.scrollTo(0, lock.windowY);
        if (clear) window.__researchScrollLock = null;
    }
    document.body.addEventListener("htmx:beforeRequest", (evt) => {
        const elt = evt.detail && evt.detail.elt;
        if (!elt || !elt.matches || !elt.matches(".research-signal-main")) return;
        if (document.activeElement && document.activeElement.blur) {
            document.activeElement.blur();
        }
        captureResearchScroll();
    });
    document.body.addEventListener("htmx:afterSwap", (evt) => {
        const target = evt.detail && evt.detail.target;
        if (!target) return;
        const isResearch =
            (target.id === "research-root") ||
            (target.querySelector && target.querySelector("#research-root"));
        if (!isResearch || !window.__researchScrollLock) return;
        // Restore after layout settles (detail card height can change).
        requestAnimationFrame(() => {
            restoreResearchScroll(false);
            requestAnimationFrame(() => restoreResearchScroll(true));
        });
    });

    // Trend Research: sync Select buttons in place (same as old checkbox flow).
    // Server toggles selection; HX-Trigger updates buttons without remounting the list.
    window.__lastResearchSelection = null;
    window.syncResearchSelection = function(detail, { toast = true } = {}) {
        const root = document.getElementById("research-root");
        if (!root || !detail) return;
        window.__lastResearchSelection = detail;
        const selected = new Set((detail.selected || []).map(String));

        root.querySelectorAll(".research-signal").forEach((row) => {
            const id = String(row.getAttribute("data-signal-id") || "");
            if (!id) return;
            row.classList.toggle("is-selected", selected.has(id));
        });

        const selectedId = selected.size ? String([...selected][0]) : "";
        const pitchMode = String(detail.pitch_btn_mode || (selectedId ? "create" : "disabled"));
        window.syncResearchPitchButton(pitchMode, selectedId, {
            show_new_pitch: !!detail.show_new_pitch,
            pitch_episode_id: detail.pitch_episode_id || "",
        });

        if (toast && detail.toast && window.showInAppToast) {
            window.showInAppToast(detail.toast, detail.toast_kind || "info", 2500);
        }
    };

    const RESEARCH_VIEW_PITCH_HTML =
        '<svg class="research-view-pitch-icon" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' +
        '<path d="M2 12s3-7 10-7 10 7 10 7-3 7-10 7-10-7-10-7Z"></path>' +
        '<circle cx="12" cy="12" r="3"></circle>' +
        "</svg><span class=\"research-view-pitch-label\">View Pitch</span>";

    window.__lastResearchPitchReady = null;

    window.syncResearchNewPitchButton = function(show, signalId, episodeId) {
        const newBtn = document.getElementById("research-new-pitch-btn");
        if (!newBtn) return;
        const sid = String(signalId || "");
        const eid = String(episodeId || "");
        newBtn.dataset.selectedSignalId = sid;
        newBtn.dataset.episodeId = eid;
        const visible = !!show && !!sid;
        if (visible) {
            newBtn.hidden = false;
            newBtn.removeAttribute("hidden");
            newBtn.disabled = false;
        } else {
            newBtn.hidden = true;
            newBtn.setAttribute("hidden", "");
        }
        const row = newBtn.closest(".research-detail-pitch-row");
        if (row) row.classList.toggle("has-new-pitch", visible);
    };

    function runResearchNewPitch(signalId, episodeId) {
        const sid = String(signalId || "");
        if (!sid || !window.htmx) return;
        const host = getResearchPitchModalHost();
        host.hidden = false;
        document.documentElement.classList.add("pitch-modal-open");
        document.body.classList.add("pitch-modal-open");
        const newBtn = document.getElementById("research-new-pitch-btn");
        if (newBtn) newBtn.disabled = true;
        if (window.showInAppToast) {
            window.showInAppToast("Creating Pitch…", "info", 0, { stickyKey: "pitch" });
        }
        window.htmx.ajax("POST", "/ui/agent0/regenerate-pitch", {
            target: "#research-pitch-modal-host",
            swap: "innerHTML",
            values: {
                signal_id: sid,
                episode_id: String(episodeId || ""),
                mode: "fresh",
            },
            indicator: "#busy",
        });
    }

    window.requestResearchNewPitch = function(signalId, episodeId) {
        const sid = String(signalId || "");
        if (!sid) return;
        openAppConfirm({
            title: "Generate a new pitch?",
            message:
                "A new episode will be created for this pitch. Your previous approved pitch, script, and video stay in Approved Pitches.",
            confirmLabel: "New Pitch",
            kind: "warn",
            action: {
                type: "callback",
                run: () => runResearchNewPitch(sid, episodeId),
            },
        });
    };

    window.syncResearchPitchButton = function(mode, signalId, opts) {
        const createBtn = document.getElementById("research-create-pitches-btn");
        if (!createBtn) return;
        const options = opts && typeof opts === "object" ? opts : {};
        const pitchMode = String(mode || "disabled");
        const sid = String(signalId || "");
        const showNew =
            Object.prototype.hasOwnProperty.call(options, "show_new_pitch")
                ? !!options.show_new_pitch
                : String(createBtn.dataset.showNewPitch || "") === "1";
        const episodeId = String(
            options.pitch_episode_id != null
                ? options.pitch_episode_id
                : createBtn.dataset.pitchEpisodeId || ""
        );
        createBtn.dataset.pitchBtnMode = pitchMode;
        createBtn.dataset.selectedSignalId = sid;
        createBtn.dataset.showNewPitch = showNew && pitchMode === "view" ? "1" : "0";
        createBtn.dataset.pitchEpisodeId = episodeId;
        createBtn.dataset.loading = "";
        createBtn.removeAttribute("hx-post");
        createBtn.removeAttribute("hx-swap");
        createBtn.removeAttribute("hx-indicator");
        createBtn.removeAttribute("hx-disabled-elt");
        createBtn.removeAttribute("disabled");
        createBtn.onclick = null;

        window.syncResearchNewPitchButton(
            pitchMode === "view" && showNew,
            sid,
            episodeId
        );

        if (pitchMode === "view") {
            createBtn.disabled = false;
            createBtn.removeAttribute("aria-disabled");
            createBtn.removeAttribute("title");
            createBtn.innerHTML = RESEARCH_VIEW_PITCH_HTML;
            createBtn.setAttribute("aria-label", "View Pitch");
            createBtn.onclick = (evt) => {
                if (evt) evt.preventDefault();
                window.openResearchPitchModal && window.openResearchPitchModal(sid);
            };
        } else if (pitchMode === "create") {
            createBtn.disabled = false;
            createBtn.removeAttribute("aria-disabled");
            createBtn.removeAttribute("title");
            createBtn.textContent = "Create Pitch";
            createBtn.setAttribute("aria-label", "Create Pitch");
            createBtn.setAttribute("hx-post", "/ui/agent0/create-pitch");
            createBtn.setAttribute("hx-swap", "none");
            createBtn.setAttribute("hx-indicator", "#busy");
            // Do not use hx-disabled-elt — it restores pre-request HTML and can wipe View Pitch.
            createBtn.onclick = function() {
                this.dataset.loading = "1";
                this.textContent = "Creating…";
                this.disabled = true;
            };
            if (window.htmx) window.htmx.process(createBtn);
        } else {
            createBtn.disabled = true;
            createBtn.title = "Select one topic from All signals first";
            createBtn.textContent = "Create Pitch";
            createBtn.setAttribute("aria-label", "Create Pitch");
        }
    };

    function getResearchPitchModalHost() {
        let host = document.getElementById("research-pitch-modal-host");
        // Always pin the overlay to <body> so fixed + backdrop blur cover the full studio.
        if (!host) {
            host = document.createElement("div");
            host.id = "research-pitch-modal-host";
            host.className = "research-pitch-modal-root";
            host.hidden = true;
            document.body.appendChild(host);
        } else if (host.parentElement !== document.body) {
            document.body.appendChild(host);
        }
        return host;
    }

    async function mountPitchModalHtml(url) {
        const host = getResearchPitchModalHost();
        const res = await fetch(url, {
            credentials: "same-origin",
            headers: { Accept: "text/html" },
        });
        if (!res.ok) throw new Error(`pitch modal ${res.status}`);
        host.innerHTML = await res.text();
        host.hidden = false;
        host.removeAttribute("hidden");
        document.documentElement.classList.add("pitch-modal-open");
        document.body.classList.add("pitch-modal-open");
        if (window.htmx) window.htmx.process(host);
    }

    window.navigateResearchPitchModal = async function(signalId, episodeId) {
        const sid = String(signalId || "").trim();
        const eid = String(episodeId || "").trim();
        if (!sid || !eid) return;
        try {
            await mountPitchModalHtml(
                "/ui/agent0/pitch-modal?signal_id=" +
                    encodeURIComponent(sid) +
                    "&episode_id=" +
                    encodeURIComponent(eid)
            );
        } catch (_err) {
            if (window.showInAppToast) {
                window.showInAppToast("Could not load that pitch", "error", 3000);
            }
        }
    };

    window.openResearchPitchModal = async function(signalId) {
        const sid = String(signalId || "").trim();
        if (!sid) {
            if (window.showInAppToast) {
                window.showInAppToast("Select a topic first", "error", 2500);
            }
            return;
        }
        try {
            await mountPitchModalHtml(
                `/ui/agent0/pitch-modal?signal_id=${encodeURIComponent(sid)}`
            );
        } catch (err) {
            if (window.showInAppToast) {
                window.showInAppToast("Could not open pitch details", "error", 3000);
            }
        }
    };

    window.openPitchModalFrom = async function(url) {
        try {
            await mountPitchModalHtml(url);
        } catch (err) {
            if (window.showInAppToast) {
                window.showInAppToast("Could not open pitch details", "error", 3000);
            }
        }
    };

    window.openEpisodePitchModal = async function(episodeId) {
        const eid = encodeURIComponent(String(episodeId || ""));
        try {
            await mountPitchModalHtml(`/ui/episodes/${eid}/pitch-modal`);
        } catch (err) {
            if (window.showInAppToast) {
                window.showInAppToast("Could not open episode pitch", "error", 3000);
            }
        }
    };

    window.closeResearchPitchModal = function() {
        const host = document.getElementById("research-pitch-modal-host");
        if (host) {
            host.hidden = true;
            host.setAttribute("hidden", "");
            host.innerHTML = "";
        }
        document.documentElement.classList.remove("pitch-modal-open");
        document.body.classList.remove("pitch-modal-open");
    };

    document.addEventListener("keydown", (evt) => {
        if (evt.key === "Escape" && document.body.classList.contains("pitch-modal-open")) {
            window.closeResearchPitchModal && window.closeResearchPitchModal();
        }
    });

    document.body.addEventListener("htmx:beforeRequest", (evt) => {
        const elt = evt.detail && evt.detail.elt;
        const path = String(
            evt.detail?.pathInfo?.requestPath ||
            evt.detail?.requestConfig?.path ||
            (elt && elt.getAttribute && elt.getAttribute("hx-post")) ||
            ""
        );
        if (path.includes("/ui/agent0/regenerate-pitch")) {
            const panel =
                (elt && elt.closest && elt.closest(".research-pitch-modal-panel")) ||
                document.querySelector(".research-pitch-modal-panel");
            if (panel) {
                panel.classList.add("is-regenerating");
                const loading = panel.querySelector(".research-pitch-modal-loading");
                if (loading) {
                    loading.hidden = false;
                    loading.setAttribute("aria-busy", "true");
                }
                const approve = panel.querySelector("[data-approve-pitch]");
                if (approve) {
                    approve.disabled = true;
                    approve.setAttribute("aria-disabled", "true");
                    approve.classList.add("is-greyed");
                }
                const notes = panel.querySelector("textarea[name='guidance']");
                if (notes) notes.disabled = true;
                const regen = panel.querySelector("[data-regenerate-pitch]");
                if (regen) regen.disabled = true;
            }
            if (window.showInAppToast) {
                window.showInAppToast("Creating Pitch…", "info", 0, { stickyKey: "pitch" });
            }
            return;
        }
        if (path.includes("/ui/agent0/create-pitch")) {
            if (window.showInAppToast) {
                window.showInAppToast("Creating Pitch…", "info", 0, { stickyKey: "pitch" });
            }
            return;
        }
        if (
            path.includes("/ui/agent0/approve-pitch") ||
            path.includes("/ui/gateway/1/approve")
        ) {
            // Close Episode Pitch immediately; script continues in the background.
            window.closeResearchPitchModal && window.closeResearchPitchModal();
            window.__scriptBusy = true;
            if (typeof syncTopBusyBar === "function") syncTopBusyBar();
            else {
                const busy = document.getElementById("busy");
                if (busy) {
                    busy.classList.add("is-busy");
                    busy.setAttribute("aria-hidden", "false");
                }
            }
            if (window.showInAppToast) {
                clearToastSnooze("script");
                window.showInAppToast("Generating Script…", "info", 0, { stickyKey: "script" });
            }
        }
    });

    document.body.addEventListener("htmx:afterRequest", (evt) => {
        const path = String(evt.detail?.pathInfo?.requestPath || evt.detail?.xhr?.responseURL || "");
        if (path.includes("/ui/agent0/create-pitch") && !evt.detail?.successful) {
            if (window.clearStickyToast) window.clearStickyToast("pitch");
        }
        if (
            !path.includes("/ui/agent0/approve-pitch") &&
            !path.includes("/ui/gateway/1/approve")
        ) {
            return;
        }
        window.closeResearchPitchModal && window.closeResearchPitchModal();
        if (!evt.detail?.successful) {
            window.__scriptBusy = false;
            if (window.clearStickyToast) window.clearStickyToast("script");
            if (window.showInAppToast) {
                window.showInAppToast("Script generation failed", "error", 4000);
            }
        } else if (window.__scriptBusy) {
            restoreAllStickyToasts();
        }
    });

    document.body.addEventListener("researchPitchReady", (evt) => {
        const detail = evt.detail || {};
        window.__lastResearchPitchReady = detail;
        const sid = detail.signal_id || "";
        const pitchOpts = {
            show_new_pitch: !!detail.show_new_pitch,
            pitch_episode_id: detail.pitch_episode_id || detail.episode_id || "",
        };
        window.syncResearchPitchButton(detail.pitch_btn_mode || "view", sid, pitchOpts);
        // HTMX may restore the button after this event — re-apply on next frames.
        requestAnimationFrame(() => {
            window.syncResearchPitchButton("view", sid, pitchOpts);
            requestAnimationFrame(() => window.syncResearchPitchButton("view", sid, pitchOpts));
        });
        // Regenerate/Improve already swapped the modal HTML — don't remount over it.
        if (!detail.keep_modal_open && sid && window.openResearchPitchModal) {
            window.openResearchPitchModal(sid);
        } else if (detail.keep_modal_open) {
            const host = document.getElementById("research-pitch-modal-host");
            if (host) {
                host.hidden = false;
                document.documentElement.classList.add("pitch-modal-open");
                document.body.classList.add("pitch-modal-open");
                if (window.htmx) window.htmx.process(host);
            }
        }
        if (window.clearStickyToast) window.clearStickyToast("pitch");
        if (window.showInAppToast && detail.toast) {
            // Brief success; sticky script toast stays in its own slot if still writing.
            window.showInAppToast(detail.toast, detail.toast_kind || "success", 2500);
        }
        if (window.__scriptBusy) restoreAllStickyToasts();
        if (detail.manual) {
            const panel = document.getElementById("manual-topic");
            if (panel) panel.open = false;
            const form = panel ? panel.querySelector("form") : null;
            if (form) form.reset();
            const submit = form ? form.querySelector("button[type='submit']") : null;
            if (submit) {
                submit.disabled = false;
                submit.textContent = "Create pitch";
            }
            if (window.htmx) {
                window.htmx.ajax("GET", "/ui/stage/0?research=today", {
                    target: "#workspace",
                    swap: "outerHTML",
                });
            }
        }
    });

    document.body.addEventListener("htmx:afterRequest", (evt) => {
        const path = String(evt.detail?.pathInfo?.requestPath || evt.detail?.xhr?.responseURL || "");
        if (path.includes("/ui/agent0/manual-pitch") && !evt.detail?.successful) {
            const submit = document.querySelector("#manual-topic button[type='submit']");
            if (submit) {
                submit.disabled = false;
                submit.textContent = "Create pitch";
            }
        }
        if (!path.includes("/ui/agent0/regenerate-pitch")) return;
        if (evt.detail?.successful) return;
        // Failed regenerate: clear loading state on the still-mounted card.
        const panel = document.querySelector(".research-pitch-modal-panel");
        if (panel) {
            panel.classList.remove("is-regenerating");
            const loading = panel.querySelector(".research-pitch-modal-loading");
            if (loading) {
                loading.hidden = true;
                loading.setAttribute("aria-busy", "false");
            }
            const approve = panel.querySelector("[data-approve-pitch]");
            if (approve) {
                approve.disabled = false;
                approve.removeAttribute("aria-disabled");
                approve.classList.remove("is-greyed");
            }
            const notes = panel.querySelector("textarea[name='guidance']");
            if (notes) notes.disabled = false;
            const regen = panel.querySelector("[data-regenerate-pitch]");
            if (regen) regen.disabled = false;
        }
        const newBtn = document.getElementById("research-new-pitch-btn");
        if (newBtn && !newBtn.hidden) newBtn.disabled = false;
        if (window.clearStickyToast) window.clearStickyToast("pitch");
        if (window.showInAppToast) {
            window.showInAppToast("Could not update pitch", "error", 4000);
        }
    });

    document.body.addEventListener("htmx:afterSettle", (evt) => {
        const path = String(evt.detail?.pathInfo?.requestPath || evt.detail?.xhr?.responseURL || "");
        const ready = window.__lastResearchPitchReady;
        if (path.includes("/ui/agent0/create-pitch") && ready && ready.signal_id) {
            window.syncResearchPitchButton(ready.pitch_btn_mode || "view", ready.signal_id);
            return;
        }
        // After open remounts #research-root, re-bind View Pitch from server-rendered data attrs.
        const btn = document.getElementById("research-create-pitches-btn");
        if (!btn) return;
        const mode = btn.dataset.pitchBtnMode || "";
        const sid = btn.dataset.selectedSignalId || "";
        if (mode === "view" && sid) {
            window.syncResearchPitchButton("view", sid, {
                show_new_pitch: String(btn.dataset.showNewPitch || "") === "1",
                pitch_episode_id: btn.dataset.pitchEpisodeId || "",
            });
        } else {
            window.syncResearchNewPitchButton(false, "", "");
        }
    });

    document.body.addEventListener("manualPitchError", () => {
        const submit = document.querySelector("#manual-topic button[type='submit']");
        if (submit) {
            submit.disabled = false;
            submit.textContent = "Create pitch";
        }
    });

    document.body.addEventListener("researchPitchError", (evt) => {
        const detail = evt.detail || {};
        const createBtn = document.getElementById("research-create-pitches-btn");
        if (createBtn && createBtn.dataset.loading === "1") {
            window.syncResearchPitchButton("create", createBtn.dataset.selectedSignalId || "");
        }
        const newBtn = document.getElementById("research-new-pitch-btn");
        if (newBtn && !newBtn.hidden) newBtn.disabled = false;
        if (window.clearStickyToast) window.clearStickyToast("pitch");
        if (window.showInAppToast) {
            window.showInAppToast(detail.message || "Pitch creation failed", "error", 4000);
        }
    });

    document.body.addEventListener("researchSelectionUpdated", (evt) => {
        window.syncResearchSelection(evt.detail || {}, { toast: true });
    });

    // Re-apply after HTMX clears hx-disabled-elt on the clicked Select button.
    document.body.addEventListener("htmx:afterRequest", (evt) => {
        const path = String(evt.detail?.pathInfo?.requestPath || evt.detail?.xhr?.responseURL || "");
        if (!path.includes("/ui/agent0/signals/") || !path.includes("/toggle")) return;
        if (window.__lastResearchSelection) {
            window.syncResearchSelection(window.__lastResearchSelection, { toast: false });
        }
    });

    // —— Animation stage: when clips finish, keep Full episode panel live ——
    window.__masterReadyToastAt = 0;

    document.body.addEventListener("masterReady", (evt) => {
        const detail = evt.detail || {};
        const now = Date.now();
        // Avoid toast spam if the last poll already flipped Ready.
        if (now - (window.__masterReadyToastAt || 0) < 8000) return;
        window.__masterReadyToastAt = now;
        if (window.showInAppToast) {
            window.showInAppToast(detail.message || "Full episode ready", "ok", 5000);
        }
        // Soft-refresh credits strip without a full page reload.
        try {
            const credits = document.getElementById("sidebar-credits-panel");
            if (credits && window.htmx) {
                window.htmx.trigger(credits, "load");
            }
        } catch (_) { /* ignore */ }
    });

    document.body.addEventListener("htmx:afterSwap", (evt) => {
        const target = evt.detail && evt.detail.target;
        if (!target || !target.id) return;
        // Scene card left the loading state → nudge master panel immediately.
        if (String(target.id).startsWith("scene-card-") && !target.classList.contains("is-loading")) {
            document.body.dispatchEvent(new CustomEvent("clipReady", {
                detail: { scene_id: String(target.id).replace("scene-card-", "") },
            }));
        }
    });

    // —— Top busy bar (HTMX + long-running Mockup / script / deferred research) ——
    window.__mockupBusy = false;
    window.__scriptBusy = false;

    function syncTopBusyBar() {
        const bar = document.getElementById("busy");
        if (!bar) return;
        const deferred = !!document.querySelector("#research-root[data-research-deferred='1']");
        // SSR / HTMX can paint Searching... before __mockupBusy is set — trust the button too.
        const searchingBtn = !!document.querySelector("#research-mockup-btn.is-searching");
        const hold = !!window.__mockupBusy || !!window.__scriptBusy || searchingBtn || deferred;
        bar.classList.toggle("is-busy", hold);
        bar.setAttribute("aria-hidden", hold ? "false" : "true");
    }

    // —— Mockup background search (survives page switches) ——
    window.__mockupPollTimer = window.__mockupPollTimer || null;
    window.__mockupFinishing = false;

    function setMockupButtonSearching(searching) {
        const btn = document.getElementById("research-mockup-btn");
        if (!btn) return;
        btn.classList.toggle("is-searching", !!searching);
        btn.textContent = searching ? "Searching..." : "Find Trends";
        if (searching) btn.setAttribute("disabled", "disabled");
        else btn.removeAttribute("disabled");
        window.__mockupBusy = !!searching;
        syncTopBusyBar();
    }

    async function fetchMockupStatus(ack = false) {
        const url = ack ? "/ui/queue/mockup/status?ack=1" : "/ui/queue/mockup/status";
        const res = await fetch(url, { credentials: "same-origin", headers: { Accept: "application/json" } });
        if (!res.ok) throw new Error(`mockup status ${res.status}`);
        return res.json();
    }

    async function finishMockupSearch(job) {
        if (window.__mockupFinishing) return;
        window.__mockupFinishing = true;
        try {
            if (window.__mockupPollTimer) {
                window.clearInterval(window.__mockupPollTimer);
                window.__mockupPollTimer = null;
            }
            const status = String(job?.status || "");
            const epId = String(job?.episode_id || "");
            if (status === "error") {
                if (window.showInAppToast) {
                    window.showInAppToast(job?.error || "Mockup search failed", "error", 6000);
                }
                setMockupButtonSearching(false);
                await fetchMockupStatus(true);
                return;
            }
            if (window.showInAppToast) {
                window.showInAppToast(job?.message || "Trends refreshed", "ok", 5000);
            }
            await fetchMockupStatus(true);
            setMockupButtonSearching(false);
            // Only the Trend Research page has a board to refresh.
            if (!document.getElementById("research-root")) return;
            // reset_signal=1 forces the Trend Signal detail card onto the new #1 topic.
            const stageUrl = "/ui/stage/0?research=today&reset_signal=1";
            const push = epId
                ? `/trend-research?episode=${encodeURIComponent(epId)}`
                : "/trend-research";
            try { history.pushState({}, "", push); } catch (_) {}
            if (window.htmx) {
                window.htmx.ajax("GET", stageUrl, {
                    target: "#workspace",
                    swap: "outerHTML",
                    indicator: "#busy",
                });
            } else {
                window.location.href = push.includes("?")
                    ? `${push}&reset_signal=1`
                    : `${push}?reset_signal=1`;
            }
        } finally {
            window.__mockupFinishing = false;
        }
    }

    window.startMockupSearchPolling = function(detail) {
        if (detail && window.showInAppToast) {
            window.showInAppToast(
                detail.message || "Searching for Trending Topics...",
                "info",
                0
            );
        }
        setMockupButtonSearching(true);
        if (window.__mockupPollTimer) {
            window.clearInterval(window.__mockupPollTimer);
        }
        window.__mockupPollTimer = window.setInterval(async () => {
            try {
                const job = await fetchMockupStatus(false);
                if (job.running) {
                    setMockupButtonSearching(true);
                    return;
                }
                if (job.status === "done" || job.status === "error") {
                    await finishMockupSearch(job);
                }
            } catch (_) {
                // Keep polling; transient network blips shouldn't stop the job.
            }
        }, 1500);
    };

    document.body.addEventListener("htmx:beforeRequest", (evt) => {
        const elt = evt.detail && evt.detail.elt;
        if (elt && elt.id === "research-mockup-btn") {
            window.__mockupBusy = true;
            // Show Searching immediately (don't wait for the swap / HX-Trigger).
            setMockupButtonSearching(true);
            syncTopBusyBar();
        }
    });

    document.body.addEventListener("htmx:afterRequest", (evt) => {
        const elt = evt.detail && evt.detail.elt;
        if (elt && (elt.id === "research-mockup-btn" || (elt.getAttribute && elt.getAttribute("data-mockup-btn")))) {
            // HTMX clears htmx-request from #busy when the POST ends; re-assert is-busy
            // so the top bar stays visible for the whole background search.
            if (window.__mockupBusy || document.querySelector("#research-mockup-btn.is-searching")) {
                syncTopBusyBar();
            }
        }
    });

    document.body.addEventListener("mockupSearchStarted", (evt) => {
        window.startMockupSearchPolling(evt.detail || {});
    });

    // —— Background Agent 1 script generation (Approve Pitch) ——
    window.__scriptPollTimer = window.__scriptPollTimer || null;
    window.__scriptFinishing = false;

    async function fetchScriptStatus(ack = false) {
        const url = ack ? "/ui/queue/script/status?ack=1" : "/ui/queue/script/status";
        const res = await fetch(url, { credentials: "same-origin", headers: { Accept: "application/json" } });
        if (!res.ok) throw new Error(`script status ${res.status}`);
        return res.json();
    }

    async function finishScriptGeneration(job) {
        if (window.__scriptFinishing) return;
        window.__scriptFinishing = true;
        try {
            if (window.__scriptPollTimer) {
                window.clearInterval(window.__scriptPollTimer);
                window.__scriptPollTimer = null;
            }
            const status = String(job?.status || "");
            const epId = String(job?.episode_id || "");
            window.__scriptBusy = false;
            if (window.clearStickyToast) window.clearStickyToast("script");
            syncTopBusyBar();
            if (status === "error") {
                if (window.showInAppToast) {
                    window.showInAppToast(job?.error || "Script generation failed", "error", 7000);
                }
                await fetchScriptStatus(true);
                return;
            }
            if (window.showInAppToast) {
                window.showInAppToast(job?.message || "Script ready", "ok", 5000);
            }
            await fetchScriptStatus(true);
            if (!document.getElementById("workspace")) return;
            const stageUrl = epId
                ? `/ui/stage/2?scene=1&episode=${encodeURIComponent(epId)}`
                : "/ui/stage/2?scene=1";
            const push = epId
                ? `/studio?stage=2&scene=1&episode=${encodeURIComponent(epId)}`
                : "/studio?stage=2&scene=1";
            try { history.pushState({}, "", push); } catch (_) {}
            if (window.htmx) {
                window.htmx.ajax("GET", stageUrl, {
                    target: "#workspace",
                    swap: "outerHTML",
                    indicator: "#busy",
                });
            } else {
                window.location.href = push;
            }
        } finally {
            window.__scriptFinishing = false;
        }
    }

    window.startScriptGenerationPolling = function(detail) {
        window.__scriptBusy = true;
        syncTopBusyBar();
        const msg =
            (detail && detail.message) ||
            window.__scriptToastMessage ||
            "Generating Script…";
        if (window.showInAppToast) {
            window.showInAppToast(msg, "info", 0, { stickyKey: "script" });
        }
        if (window.__scriptPollTimer) {
            window.clearInterval(window.__scriptPollTimer);
        }
        window.__scriptPollTimer = window.setInterval(async () => {
            try {
                const job = await fetchScriptStatus(false);
                if (job.running) {
                    window.__scriptBusy = true;
                    syncTopBusyBar();
                    // Keep / refresh sticky corner text (survives New Pitch toasts).
                    const liveMsg = String(job.message || "").trim();
                    if (liveMsg && liveMsg !== window.__scriptToastMessage) {
                        window.showInAppToast(liveMsg, "info", 0, { stickyKey: "script" });
                    } else {
                        restoreStickyScriptToast();
                    }
                    return;
                }
                if (job.status === "done" || job.status === "error") {
                    await finishScriptGeneration(job);
                }
            } catch (_) {
                // Keep polling through transient blips.
            }
        }, 1500);
    };

    document.body.addEventListener("scriptGenerationStarted", (evt) => {
        const detail = evt.detail || {};
        clearToastSnooze("script");
        window.startScriptGenerationPolling(detail);
        // Approve Pitch → never show Create Pitch again for this topic.
        const sid =
            String(detail.signal_id || "").trim() ||
            String(
                document.getElementById("research-create-pitches-btn")?.dataset
                    ?.selectedSignalId || ""
            ).trim();
        if (sid && window.syncResearchPitchButton) {
            const pitchOpts = {
                show_new_pitch: detail.show_new_pitch !== false,
                pitch_episode_id:
                    detail.pitch_episode_id || detail.episode_id || "",
            };
            window.syncResearchPitchButton("view", sid, pitchOpts);
            requestAnimationFrame(() =>
                window.syncResearchPitchButton("view", sid, pitchOpts)
            );
        }
    });

    // Resume Searching / script-generation state after any full/partial page load.
    async function resumeMockupSearchIfNeeded() {
        try {
            const job = await fetchMockupStatus(false);
            if (job.running) {
                window.startMockupSearchPolling({
                    message: job.message || "Searching for Trending Topics...",
                });
            } else if (job.status === "done" || job.status === "error") {
                await finishMockupSearch(job);
            } else {
                setMockupButtonSearching(false);
            }
        } catch (_) {}
        syncTopBusyBar();
    }

    async function resumeScriptGenerationIfNeeded() {
        try {
            const job = await fetchScriptStatus(false);
            if (job.running) {
                window.startScriptGenerationPolling({
                    message: job.message || "Generating Script…",
                    episode_id: job.episode_id || "",
                });
            } else if (job.status === "done" || job.status === "error") {
                await finishScriptGeneration(job);
            } else {
                window.__scriptBusy = false;
            }
        } catch (_) {}
        syncTopBusyBar();
    }

    function sleep(ms) {
        return new Promise((resolve) => window.setTimeout(resolve, ms));
    }

    function setPublishRunStep(stepKey, state) {
        const item = document.querySelector(`#publish-run-steps [data-step="${stepKey}"]`);
        if (!item) return;
        item.classList.remove("is-pending", "is-active", "is-done");
        item.classList.add(state);
    }

    const PUBLISH_CHANNEL_META = {
        youtube_shorts: { step: "youtube", label: "YouTube Shorts" },
        tiktok: { step: "tiktok", label: "TikTok" },
        instagram_reels: { step: "instagram", label: "Instagram Reels" },
        shopify: { step: "shopify", label: "Shopify listing" },
    };

    const SOCIAL_APPROVE_FIELDS = {
        youtube_shorts: "#publish-yt-title",
        tiktok: "#publish-tt-caption",
        instagram_reels: "#publish-ig-caption",
    };

    function socialApproveCard(channel) {
        const selector = SOCIAL_APPROVE_FIELDS[channel];
        const field = selector ? document.querySelector(selector) : null;
        return field ? field.closest(".publish-platform-card") : null;
    }

    const SOCIAL_APPROVE_LABELS = {
        youtube_shorts: "Approve YouTube",
        tiktok: "Approve TikTok",
        instagram_reels: "Approve Instagram",
    };

    function approvedActionButton() {
        const button = document.createElement("button");
        button.className = "btn btn-ghost";
        button.type = "button";
        button.disabled = true;
        button.textContent = "Approved";
        return button;
    }

    function approveActionButton(channel) {
        const button = document.createElement("button");
        button.className = "btn btn-primary";
        button.type = "button";
        button.setAttribute("data-publish-approve", channel);
        button.textContent = SOCIAL_APPROVE_LABELS[channel] || "Approve";
        return button;
    }

    function ensureApprovedBadge(card) {
        const head = card && card.querySelector(".publish-platform-head");
        if (!head || head.querySelector(".badge.badge-ok")) return;
        const badge = document.createElement("span");
        badge.className = "badge badge-ok";
        badge.textContent = "Approved";
        head.appendChild(badge);
    }

    function markSocialChannelApproved(channel) {
        const card = socialApproveCard(channel);
        if (!card) return;
        card.classList.add("is-approved");
        ensureApprovedBadge(card);
        const approveBtn = card.querySelector(`[data-publish-approve="${channel}"]`);
        if (approveBtn) approveBtn.replaceWith(approvedActionButton());
    }

    function socialChannelSettled(channel) {
        const card = socialApproveCard(channel);
        if (!card) return false;
        if (card.classList.contains("is-approved") || card.classList.contains("is-published")) return true;
        return !card.querySelector(`[data-publish-approve="${channel}"]`);
    }

    function socialChannelsApproved() {
        return Object.keys(SOCIAL_APPROVE_FIELDS).every(socialChannelSettled);
    }

    function syncSocialApproveChrome() {
        if (!socialChannelsApproved()) return;
        const approveAll = document.querySelector("[data-publish-approve-all]");
        if (approveAll) {
            const done = document.createElement("span");
            done.className = "btn btn-ghost disabled publish-all-approved-label";
            done.textContent = "All approved";
            approveAll.replaceWith(done);
        }
        const publishBtn = document.getElementById("publish-social-btn");
        if (!publishBtn) return;
        publishBtn.disabled = false;
        publishBtn.removeAttribute("title");
        publishBtn.textContent = "Publish all";
        publishBtn.onclick = function () {
            return window.startPublishAuthorize && window.startPublishAuthorize(this);
        };
    }

    function resetSocialChannelApproval(channel) {
        const card = socialApproveCard(channel);
        if (!card || card.classList.contains("is-published")) return;
        card.classList.remove("is-approved");
        const badge = card.querySelector(".publish-platform-head .badge.badge-ok");
        if (badge && badge.textContent.trim() === "Approved") badge.remove();
        const approvedBtn = Array.from(card.querySelectorAll(".publish-platform-actions button")).find(
            (button) => button.disabled && button.textContent.trim() === "Approved"
        );
        if (approvedBtn) approvedBtn.replaceWith(approveActionButton(channel));
    }

    function restoreApproveAllButton() {
        const host = document.getElementById("publish-social-head-actions");
        if (!host || host.querySelector("[data-publish-approve-all]")) return;
        const approvedLabel = host.querySelector(".publish-all-approved-label");
        const button = document.createElement("button");
        button.className = "btn btn-primary publish-approve-all-btn";
        button.type = "button";
        button.setAttribute("data-publish-approve-all", "");
        button.textContent = "Approve all";
        if (approvedLabel) approvedLabel.replaceWith(button);
        else host.appendChild(button);
    }

    function disableAuthorizePublish() {
        const publishBtn = document.getElementById("publish-social-btn");
        if (!publishBtn) return;
        publishBtn.disabled = true;
        publishBtn.setAttribute("title", "Approve YouTube, TikTok, and Instagram first");
        publishBtn.textContent = "Publish";
        publishBtn.onclick = null;
    }

    function socialApproveFormData() {
        const form = document.getElementById("publish-social-form");
        return form ? new FormData(form) : new FormData();
    }

    async function postPublishApproval(url) {
        const response = await fetch(url, {
            method: "POST",
            body: socialApproveFormData(),
            credentials: "same-origin",
            headers: { Accept: "application/json" },
        });
        let payload = {};
        try {
            payload = await response.json();
        } catch (_) {
            payload = {};
        }
        if (!response.ok || payload.ok === false) {
            throw new Error(payload.error || "Could not save the approval.");
        }
        return payload;
    }

    async function approvePublishChannel(channel, btn) {
        if (!channel || (btn && btn.dataset.busy === "1")) return;
        if (btn) btn.dataset.busy = "1";
        const scrollY = window.scrollY || window.pageYOffset || 0;
        markSocialChannelApproved(channel);
        syncSocialApproveChrome();
        window.scrollTo(0, scrollY);
        try {
            await postPublishApproval(`/ui/publish/approve/${encodeURIComponent(channel)}`);
        } catch (err) {
            if (window.showInAppToast) {
                window.showInAppToast(err.message || "Could not save the approval.", "error", 4000);
            }
            window.location.reload();
        }
    }

    async function approveAllSocialChannels(btn) {
        if (btn && btn.dataset.busy === "1") return;
        if (btn) btn.dataset.busy = "1";
        const scrollY = window.scrollY || window.pageYOffset || 0;
        Object.keys(SOCIAL_APPROVE_FIELDS).forEach(markSocialChannelApproved);
        syncSocialApproveChrome();
        window.scrollTo(0, scrollY);
        try {
            await postPublishApproval("/ui/publish/approve-social-all");
        } catch (err) {
            if (window.showInAppToast) {
                window.showInAppToast(err.message || "Could not save the approval.", "error", 4000);
            }
            window.location.reload();
        }
    }

    async function resetSocialApprovals(btn) {
        if (btn && btn.dataset.busy === "1") return;
        if (btn) btn.dataset.busy = "1";
        const scrollY = window.scrollY || window.pageYOffset || 0;
        Object.keys(SOCIAL_APPROVE_FIELDS).forEach(resetSocialChannelApproval);
        restoreApproveAllButton();
        disableAuthorizePublish();
        window.scrollTo(0, scrollY);
        try {
            await postPublishApproval("/ui/publish/reset-social");
        } catch (err) {
            if (window.showInAppToast) {
                window.showInAppToast(err.message || "Could not reset approvals.", "error", 4000);
            }
            window.location.reload();
        } finally {
            if (btn) btn.dataset.busy = "0";
        }
    }

    document.body.addEventListener("click", (event) => {
        const resetBtn = event.target.closest && event.target.closest("[data-publish-reset-social]");
        if (resetBtn) {
            event.preventDefault();
            resetSocialApprovals(resetBtn);
            return;
        }
        const approveAll = event.target.closest && event.target.closest("[data-publish-approve-all]");
        if (approveAll) {
            event.preventDefault();
            approveAllSocialChannels(approveAll);
            return;
        }
        const approveBtn = event.target.closest && event.target.closest("[data-publish-approve]");
        if (!approveBtn) return;
        event.preventDefault();
        approvePublishChannel(approveBtn.getAttribute("data-publish-approve"), approveBtn);
    });

    /** Publish one approved card (YouTube/TikTok = live APIs). */
    window.startPublishChannel = async function (channel, btn, options) {
        const resumed = Boolean(options && options.resumed);
        const meta = PUBLISH_CHANNEL_META[channel];
        const overlay = document.getElementById("publish-run-overlay");
        const statusEl = document.getElementById("publish-run-status");
        const titleEl = document.getElementById("publish-run-title");
        const subEl = document.getElementById("publish-run-sub");
        if (!overlay || !meta) return false;

        if (btn) {
            btn.disabled = true;
            btn.setAttribute("aria-busy", "true");
        }

        overlay.hidden = false;
        document.body.classList.add("publish-run-open");
        if (titleEl) titleEl.textContent = `Publishing ${meta.label}`;
        const liveChannel = channel === "youtube_shorts" || channel === "tiktok";
        if (subEl) {
            subEl.textContent = liveChannel
                ? "Live pipeline — uploading to the platform."
                : "Stub channel — simulated handoff.";
        }

        Object.keys(PUBLISH_CHANNEL_META).forEach((key) => {
            const stepKey = PUBLISH_CHANNEL_META[key].step;
            setPublishRunStep(stepKey, key === channel ? "is-pending" : "is-pending");
            const item = document.querySelector(`#publish-run-steps [data-step="${stepKey}"]`);
            if (item) item.hidden = key !== channel;
        });
        const doneItem = document.querySelector('#publish-run-steps [data-step="done"]');
        if (doneItem) doneItem.hidden = false;
        setPublishRunStep("done", "is-pending");

        try {
            setPublishRunStep(meta.step, "is-active");
            if (statusEl) statusEl.textContent = `Posting to ${meta.label}…`;
            await sleep(700);
            setPublishRunStep(meta.step, "is-done");
            setPublishRunStep("done", "is-active");
            if (statusEl) statusEl.textContent = "Saving publish result…";

            const publishUrl = `/ui/publish/run/${encodeURIComponent(channel)}` + (resumed ? "?resumed=1" : "");
            if (window.htmx) {
                window.htmx.ajax("POST", publishUrl, {
                    target: "#workspace",
                    swap: "outerHTML",
                    indicator: "#busy",
                });
            } else {
                const form = document.createElement("form");
                form.method = "POST";
                form.action = publishUrl;
                document.body.appendChild(form);
                form.submit();
            }
        } catch (err) {
            if (statusEl) statusEl.textContent = "Publish failed — try again.";
            overlay.hidden = true;
            document.body.classList.remove("publish-run-open");
            if (btn) {
                btn.disabled = false;
                btn.removeAttribute("aria-busy");
            }
            if (window.showInAppToast) {
                window.showInAppToast(String(err && err.message ? err.message : err), "error");
            }
        }
        return false;
    };
    window.startDummyPublishChannel = window.startPublishChannel;

    function socialPublishFormData() {
        const form = document.getElementById("publish-social-form");
        return form ? new FormData(form) : new FormData();
    }

    async function saveSocialPublishCopy() {
        const form = document.getElementById("publish-social-form");
        if (!form) return true;
        const response = await fetch("/ui/publish/social", {
            method: "POST",
            body: socialPublishFormData(),
            credentials: "same-origin",
            headers: { Accept: "application/json" },
        });
        if (!response.ok) {
            throw new Error("Could not save the social copy before publishing.");
        }
        return true;
    }

    async function runSocialPublishAll(btn, options) {
        const resumed = Boolean(options && options.resumed);
        const overlay = document.getElementById("publish-run-overlay");
        const statusEl = document.getElementById("publish-run-status");
        const titleEl = document.getElementById("publish-run-title");
        const subEl = document.getElementById("publish-run-sub");
        if (!overlay) return false;

        if (btn) {
            btn.disabled = true;
            btn.setAttribute("aria-busy", "true");
        }

        overlay.hidden = false;
        document.body.classList.add("publish-run-open");
        if (titleEl) titleEl.textContent = "Publishing episode";
        if (subEl) subEl.textContent = "Posting to YouTube, TikTok, and Instagram.";

        document.querySelectorAll("#publish-run-steps [data-step]").forEach((item) => {
            item.hidden = false;
            item.classList.remove("is-pending", "is-active", "is-done");
            item.classList.add("is-pending");
        });
        setPublishRunStep("youtube", "is-active");
        if (statusEl) statusEl.textContent = "Publishing YouTube, TikTok, and Instagram…";

        try {
            if (!resumed) {
                await saveSocialPublishCopy();
            }
            const publishUrl = "/ui/publish/run-social-all" + (resumed ? "?resumed=1" : "");
            if (window.htmx) {
                window.htmx.ajax("POST", publishUrl, {
                    target: "#workspace",
                    swap: "outerHTML",
                    indicator: "#busy",
                    values: Object.fromEntries(socialPublishFormData().entries()),
                });
            } else {
                const form = document.createElement("form");
                form.method = "POST";
                form.action = publishUrl;
                document.body.appendChild(form);
                form.submit();
            }
        } catch (err) {
            if (statusEl) statusEl.textContent = "Publish failed — try again.";
            overlay.hidden = true;
            document.body.classList.remove("publish-run-open");
            if (btn) {
                btn.disabled = false;
                btn.removeAttribute("aria-busy");
            }
            if (window.showInAppToast) {
                window.showInAppToast(String(err && err.message ? err.message : err), "error");
            }
        }
        return false;
    }

    /** Confirm, then publish YouTube, TikTok, and Instagram together. */
    window.startPublishAuthorize = async function (btn) {
        const merchCard = document.getElementById("merch-image-card");
        const withMerch = Boolean(btn && btn.getAttribute("data-merch-publish") === "1"
            && merchCard && merchCard.getAttribute("data-approved") === "1");
        if (typeof window.openAppConfirm !== "function") {
            return runSocialPublishAll(btn);
        }
        window.openAppConfirm({
            title: "Check everything before publish",
            message: "Check the YouTube, TikTok, and Instagram details carefully before publishing. Confirm to post this episode to all three social platforms."
                + (withMerch ? " The selected merch products will also be published to Shopify." : ""),
            confirmLabel: "Confirm",
            kind: "action",
            action: {
                type: "callback",
                run: function () {
                    runSocialPublishAll(btn);
                },
            },
        });
        return false;
    };
    window.startDummyPublishAuthorize = window.startPublishAuthorize;

    /** Merch product picker beside the merch image. */
    function merchPickerProblem(catalog) {
        const optionsMode = catalog.hasAttribute("data-merch-options");
        for (const option of catalog.querySelectorAll("[data-merch-option]")) {
            const check = option.querySelector("[data-merch-check]");
            if (!optionsMode && check && !check.checked) continue;
            const adjust = option.querySelector("[data-merch-adjust]");
            if (adjust && adjust.disabled) continue;
            const name = option.querySelector(".merch-option-title").textContent;
            for (const group of option.querySelectorAll("[data-merch-required]")) {
                if (!group.querySelector("input:checked")) {
                    const kind = group.getAttribute("data-merch-required");
                    return kind === "preview color"
                        ? `Choose a preview color for ${name}.`
                        : `Choose at least one ${kind} for ${name}.`;
                }
            }
            const priceInput = option.querySelector("[data-merch-price]");
            const price = Number(priceInput && priceInput.value);
            if (!(price > 0 && price <= 10000)) return `Set a price above $0 for ${name}.`;
        }
        return "";
    }

    function showMerchCardPreviewLoading(card) {
        const slide = (card && card.querySelector("[data-merch-slide].is-active")) || card;
        const shot = slide && slide.querySelector(".merch-card-shot");
        if (!shot) return;
        shot.classList.add("merch-image-loading");
        shot.setAttribute("role", "status");
        shot.innerHTML = '<span class="merch-loading-text"><span class="research-pitch-modal-spinner merch-spinner is-small" aria-hidden="true"></span><span class="merch-option-meta">Creating preview…</span></span>';
        card.querySelectorAll("[data-merch-review-color]").forEach((input) => { input.disabled = true; });
    }

    function showMerchPreviewSlide(card, index) {
        const slides = Array.from(card.querySelectorAll("[data-merch-slide]"));
        if (!slides.length) return;
        const next = ((index % slides.length) + slides.length) % slides.length;
        slides.forEach((slide, i) => {
            const active = i === next;
            slide.hidden = !active;
            slide.classList.toggle("is-active", active);
        });
        const active = slides[next];
        const productId = active.getAttribute("data-product-id") || "";
        const label = active.getAttribute("data-product-label") || "this product";
        card.setAttribute("data-product-id", productId);
        const remove = card.querySelector("[data-merch-remove-product]");
        if (remove) {
            remove.setAttribute("hx-vals", JSON.stringify({ product_id: productId }));
            remove.setAttribute("hx-confirm", `Remove ${label} from this merch?`);
            remove.setAttribute("aria-label", `Remove ${label}`);
            remove.setAttribute("title", `Remove ${label}`);
            if (window.htmx) window.htmx.process(remove);
        }
    }

    function syncMerchPicker(picker) {
        const catalog = picker && picker.querySelector("[data-merch-catalog]");
        if (!catalog) return;
        if (catalog.hasAttribute("data-merch-options")) {
            syncMerchOptions(picker, catalog);
            return;
        }
        const max = Number(catalog.getAttribute("data-max")) || 10;
        const checks = Array.from(catalog.querySelectorAll("[data-merch-check]:not([data-merch-broken])"));
        const count = checks.filter((c) => c.checked).length;
        checks.forEach((c) => {
            c.disabled = !c.checked && count >= max;
            const card = c.closest("[data-merch-option]");
            const adjust = card.querySelector("[data-merch-adjust]");
            if (adjust) {
                adjust.hidden = false;
                adjust.disabled = !c.checked;
            }
        });
        const label = picker.querySelector("[data-merch-count]");
        if (label) {
            label.textContent = count >= max ? `${count} selected (limit)` : `${count} selected`;
        }
        const problem = merchPickerProblem(catalog);
        const error = picker.querySelector("#merch-picker-error");
        if (error) error.textContent = problem;
        const approve = picker.querySelector("[data-merch-approve]");
        if (approve) approve.disabled = count === 0 || Boolean(problem);
    }

    /** Editor for the products already on the merch. Save unlocks once something differs. */
    function syncMerchOptions(picker, catalog) {
        const sets = Array.from(catalog.querySelectorAll("[data-merch-adjust]"));
        let changed = 0;
        let kept = 0;
        sets.forEach((set) => {
            const remove = set.closest("[data-merch-option]").querySelector("[data-merch-remove]");
            set.disabled = Boolean(remove && remove.checked);
            if (!set.disabled) kept += 1;
            const differs = set.disabled || Array.from(set.querySelectorAll("input")).some((input) => (
                input.type === "checkbox" || input.type === "radio" ? input.checked !== input.defaultChecked
                    : Number(input.value) !== Number(input.defaultValue)));
            if (differs) changed += 1;
        });
        const label = picker.querySelector("[data-merch-count]");
        if (label) label.textContent = changed ? `${changed} changed` : "No changes";
        const problem = sets.length && !kept ? "Keep at least one product." : merchPickerProblem(catalog);
        const error = picker.querySelector("#merch-picker-error");
        if (error) error.textContent = problem;
        const approve = picker.querySelector("[data-merch-approve]");
        if (approve) approve.disabled = changed === 0 || Boolean(problem);
    }

    function punchlineInput(picker) {
        if (picker.dataset.punchlinePicker === "design") return picker.querySelector('input[name="punchline"]');
        return picker.parentElement.querySelector(".merch-punchline-input");
    }

    document.addEventListener("change", (event) => {
        const select = event.target;
        if (!select.matches || !select.matches("[data-punchline-choice]")) return;
        const picker = select.closest("[data-punchline-picker]");
        const input = picker && punchlineInput(picker);
        if (!input) return;
        const line = select.value;
        if (picker.dataset.punchlinePicker === "design") {
            input.hidden = Boolean(line);
            if (line) {
                input.value = line;
            } else {
                input.focus();
                input.select();
            }
            return;
        }
        input.readOnly = false;
        if (line) {
            input.value = line;
            finishEpisodeRename(input, { submit: true });
        } else {
            input.classList.add("is-editing");
            autosizeTitleField(input);
            input.focus();
            input.select();
        }
    });

    document.addEventListener("invalid", (event) => {
        const input = event.target;
        if (input.hidden && input.closest && input.closest("[data-punchline-picker]")) input.hidden = false;
    }, true);

    // Keep the field usable if the suggestions could not be loaded.
    function punchlineLoadFailed(event) {
        const slot = event.detail && event.detail.elt;
        const select = slot && slot.matches && slot.matches(".punchline-slot") && slot.querySelector("[aria-busy]");
        if (!select) return;
        select.disabled = false;
        select.removeAttribute("aria-busy");
        select.add(new Option("Custom…", ""));
    }
    document.addEventListener("htmx:responseError", punchlineLoadFailed);
    document.addEventListener("htmx:sendError", punchlineLoadFailed);

    // A text-only design has no character to pose.
    document.addEventListener("change", (event) => {
        if (!event.target.matches || !event.target.matches("[data-merch-character]")) return;
        const field = event.target.form.querySelector('[data-merch-choice="pose"]');
        if (!field) return;
        const select = field.querySelector("select");
        const custom = field.querySelector("input");
        const off = event.target.value === "none";
        field.hidden = off;
        select.disabled = off;
        custom.hidden = custom.disabled = off || select.value !== "custom";
    });

    // Pose and template pickers with example images. The hidden select keeps the form value.
    function syncMerchChoice(field) {
        const select = field.querySelector("select");
        const trigger = field.querySelector("[data-merch-choice-trigger]");
        if (!select || !trigger) return;
        let chosen = null;
        field.querySelectorAll(".merch-choice-option").forEach((option) => {
            const on = option.dataset.value === select.value;
            option.setAttribute("aria-selected", String(on));
            if (on) chosen = option;
        });
        if (!chosen) return;
        const thumb = chosen.querySelector(".merch-choice-thumb").cloneNode(true);
        trigger.querySelector("[data-merch-choice-thumb]").replaceChildren(...thumb.childNodes);
        trigger.querySelector("[data-merch-choice-value]").textContent = chosen.querySelector(".merch-choice-label").textContent;
    }

    function closeMerchChoices(except) {
        document.querySelectorAll("[data-merch-choice-menu]:not([hidden])").forEach((menu) => {
            if (menu === except) return;
            menu.hidden = true;
            menu.parentElement.querySelector("[data-merch-choice-trigger]").setAttribute("aria-expanded", "false");
        });
    }

    function openMerchChoice(trigger) {
        const menu = trigger.parentElement.querySelector("[data-merch-choice-menu]");
        closeMerchChoices(menu);
        menu.hidden = false;
        menu.classList.remove("is-right");
        if (menu.getBoundingClientRect().right > document.documentElement.clientWidth - 8) menu.classList.add("is-right");
        trigger.setAttribute("aria-expanded", "true");
        const current = menu.querySelector('[aria-selected="true"]') || menu.querySelector(".merch-choice-option");
        current.focus({ preventScroll: true });
        menu.scrollIntoView({ block: "nearest" });
    }

    function initMerchChoices(root) {
        (root || document).querySelectorAll("[data-merch-choice]").forEach((field) => {
            const trigger = field.querySelector("[data-merch-choice-trigger]");
            if (!trigger || !trigger.hidden) return;
            field.querySelector("select").hidden = true;
            trigger.hidden = false;
            syncMerchChoice(field);
        });
    }
    initMerchChoices();
    document.addEventListener("htmx:load", () => initMerchChoices());
    document.addEventListener("htmx:afterSettle", () => initMerchChoices());

    document.addEventListener("click", (event) => {
        const trigger = event.target.closest("[data-merch-choice-trigger]");
        if (trigger) {
            if (trigger.getAttribute("aria-expanded") === "true") closeMerchChoices();
            else openMerchChoice(trigger);
            return;
        }
        const option = event.target.closest(".merch-choice-option");
        if (option) {
            const field = option.closest("[data-merch-choice]");
            const select = field.querySelector("select");
            closeMerchChoices();
            field.querySelector("[data-merch-choice-trigger]").focus({ preventScroll: true });
            select.value = option.dataset.value;
            syncMerchChoice(field);
            select.dispatchEvent(new Event("change", { bubbles: true }));
            return;
        }
        if (!event.target.closest("[data-merch-choice-menu]")) closeMerchChoices();
    });

    document.addEventListener("keydown", (event) => {
        const menu = document.querySelector("[data-merch-choice-menu]:not([hidden])");
        if (!menu) return;
        const trigger = menu.parentElement.querySelector("[data-merch-choice-trigger]");
        if (event.key === "Escape" || event.key === "Tab") {
            if (event.key === "Escape") event.preventDefault();
            closeMerchChoices();
            trigger.focus({ preventScroll: true });
            return;
        }
        const options = [...menu.querySelectorAll(".merch-choice-option")];
        const index = options.indexOf(document.activeElement);
        if (index < 0) return;
        const columns = getComputedStyle(menu).gridTemplateColumns.split(" ").length;
        const step = { ArrowRight: 1, ArrowLeft: -1, ArrowDown: columns, ArrowUp: -columns }[event.key];
        if (!step) return;
        event.preventDefault();
        options[Math.min(options.length - 1, Math.max(0, index + step))].focus();
    });

    document.addEventListener("change", (event) => {
        if (!event.target.matches || !event.target.matches("[data-merch-choice] select")) return;
        const custom = event.target.closest("[data-merch-choice]").querySelector("input");
        const on = event.target.value === "custom";
        custom.hidden = !on;
        custom.disabled = !on;
        if (on) custom.focus();
    });

    function closeMerchColorPops(except) {
        document.querySelectorAll("[data-merch-more]").forEach((btn) => {
            if (btn === except) return;
            btn.setAttribute("aria-expanded", "false");
            const pop = btn.closest(".merch-variant-row") && btn.closest(".merch-variant-row").querySelector(".merch-color-pop");
            if (pop) pop.hidden = true;
        });
    }

    document.addEventListener("click", (event) => {
        const more = event.target.closest && event.target.closest("[data-merch-more]");
        if (more) {
            event.preventDefault();
            const pop = more.closest(".merch-variant-row") && more.closest(".merch-variant-row").querySelector(".merch-color-pop");
            const open = more.getAttribute("aria-expanded") !== "true";
            closeMerchColorPops(more);
            more.setAttribute("aria-expanded", open ? "true" : "false");
            if (pop) pop.hidden = !open;
            return;
        }
        if (!event.target.closest || !event.target.closest(".merch-color-pop")) closeMerchColorPops();
    });
    document.addEventListener("keydown", (event) => {
        if (event.key === "Escape") closeMerchColorPops();
    });

    function syncMerchPricing(form) {
        const box = form && form.querySelector("[data-merch-pricing]");
        const sell = box && box.querySelector("[data-merch-sell]");
        if (!sell) return;
        const money = (n) => `${n < 0 ? "-" : ""}$${Math.abs(n).toFixed(2)}`;
        const span = (a, b) => (Math.abs(b - a) < 0.005 ? money(a) : `${money(a)}–${money(b)}`);
        const picked = (name) => new Set([...form.querySelectorAll(`input[name="${name}"]:checked`)].map((i) => i.value));
        const colors = picked("colors");
        const sizes = picked("sizes");
        const costs = JSON.parse(box.dataset.costs || "[]")
            .filter((v) => (!v.color || colors.has(v.color)) && (!v.size || sizes.has(v.size)))
            .map((v) => v.cost / 100);
        const price = Number(form.querySelector('input[name="price"]').value) || 0;
        const ship = Number(box.dataset.ship) || 0;
        const fee = price > 0 ? Math.round((price * 0.03 + 0.30) * 100) / 100 : 0;
        const set = (key, text, loss = false) => {
            const el = box.querySelector(`[data-merch-${key}]`);
            el.textContent = text;
            el.classList.toggle("is-loss", loss);
        };
        set("sell", money(price));
        if (!costs.length || price <= 0) {
            ["expenses", "profit"].forEach((key) => set(key, "—"));
            return;
        }
        const low = Math.min(...costs) + ship + fee;
        const high = Math.max(...costs) + ship + fee;
        const loss = price < high;
        set("expenses", span(low, high));
        set("profit", span(price - high, price - low), loss);
    }

    ["input", "change"].forEach((type) => document.addEventListener(type, (event) => {
        const form = event.target.closest && event.target.closest("form.merch-editor");
        if (form) syncMerchPricing(form);
    }));

    document.addEventListener("change", (event) => {
        const color = event.target.matches && event.target.matches("[data-merch-color]") ? event.target : null;
        if (color) {
            const card = color.closest("[data-merch-option]");
            const check = card && card.querySelector("[data-merch-check]");
            if (check && !check.checked && !check.disabled) {
                const catalog = check.closest("[data-merch-catalog]");
                const max = Number(catalog && catalog.getAttribute("data-max")) || 10;
                const count = catalog ? catalog.querySelectorAll("[data-merch-check]:checked").length : 0;
                if (count < max) check.checked = true;
            }
        }
        const review = event.target.matches && event.target.matches("[data-merch-review-color]") ? event.target : null;
        if (review) {
            const card = review.closest("[data-merch-preview-card]");
            const host = document.getElementById("merch-image-card");
            const episodeId = (host && host.getAttribute("data-episode-id"))
                || (window.location.search.match(/episode=([^&]+)/) || [])[1]
                || "";
            const slide = review.closest("[data-merch-slide]");
            const productId = (slide && slide.getAttribute("data-product-id")) || (card && card.getAttribute("data-product-id")) || "";
            if (card && episodeId && window.htmx) {
                showMerchCardPreviewLoading(card);
                window.htmx.ajax("POST", `/ui/merch/${episodeId}/preview-color`, {
                    target: "#merch-image-card",
                    swap: "outerHTML",
                    values: { product_id: productId, color: review.value },
                });
            }
            return;
        }
        const picker = event.target.closest && event.target.closest("[data-merch-picker]");
        if (picker) syncMerchPicker(picker);
    });
    document.addEventListener("click", (event) => {
        const arrow = event.target.closest && event.target.closest("[data-merch-slide-prev], [data-merch-slide-next]");
        if (!arrow) return;
        const card = arrow.closest("[data-merch-preview-card]");
        if (!card) return;
        const slides = Array.from(card.querySelectorAll("[data-merch-slide]"));
        const current = Math.max(0, slides.findIndex((slide) => slide.classList.contains("is-active")));
        showMerchPreviewSlide(card, current + (arrow.hasAttribute("data-merch-slide-next") ? 1 : -1));
    });

    document.addEventListener("input", (event) => {
        if (!event.target.matches || !event.target.matches("[data-merch-price]")) return;
        const label = event.target.closest("[data-merch-option]").querySelector("[data-merch-price-label]");
        const price = Number(event.target.value);
        if (label && price > 0) label.textContent = `$${price.toFixed(2)}`;
        syncMerchPicker(event.target.closest("[data-merch-picker]"));
    });

    function merchDiscardMarkup() {
        return '<span class="research-pitch-modal-spinner merch-spinner is-small" aria-hidden="true"></span>Removing…';
    }

    function showMerchDiscarding(btn) {
        btn.classList.add("is-removing");
        btn.setAttribute("aria-busy", "true");
        const card = document.getElementById("merch-image-card");
        if (!card) return;
        card.querySelectorAll(".merch-products-tools .btn, .merch-review-actions .btn").forEach((el) => {
            if (el !== btn) el.disabled = true;
        });
        const list = card.querySelector("[data-merch-new]");
        if (!list) return;
        list.querySelectorAll(".merch-preview-card, li").forEach((item) => {
            item.classList.add("is-removing");
            const shots = item.querySelector(".merch-card-shot, .merch-preview-shots, .merch-preview-frame");
            if (shots && !shots.dataset.merchSaved) {
                shots.dataset.merchSaved = "1";
                shots.hidden = true;
                const loading = document.createElement("div");
                loading.className = (shots.classList.contains("merch-card-shot") ? "merch-card-shot" : "merch-preview-frame") + " merch-image-loading merch-removing-frame";
                loading.setAttribute("role", "status");
                loading.innerHTML = '<span class="merch-loading-text"><span class="research-pitch-modal-spinner merch-spinner is-small" aria-hidden="true"></span><span class="merch-option-meta">Removing…</span></span>';
                shots.after(loading);
            }
            const meta = item.querySelector(".merch-option-text .merch-option-meta");
            if (meta && !meta.dataset.merchSaved) {
                meta.dataset.merchSaved = meta.innerHTML;
                meta.innerHTML = '<span class="merch-sending">' + merchDiscardMarkup() + '</span>';
            }
        });
    }

    function restoreMerchDiscarding() {
        const card = document.getElementById("merch-image-card");
        if (!card) return;
        const btn = card.querySelector("[data-merch-discard]");
        if (btn) {
            btn.classList.remove("is-removing");
            btn.removeAttribute("aria-busy");
            btn.disabled = false;
        }
        card.querySelectorAll(".merch-products-tools .btn, .merch-review-actions .btn").forEach((el) => {
            el.disabled = false;
        });
        card.querySelectorAll("[data-merch-new] .is-removing").forEach((item) => {
            item.classList.remove("is-removing");
            item.querySelectorAll(".merch-removing-frame").forEach((el) => el.remove());
            item.querySelectorAll("[data-merch-saved]").forEach((el) => {
                if (el.dataset.merchSaved && el.dataset.merchSaved !== "1") el.innerHTML = el.dataset.merchSaved;
                el.hidden = false;
                delete el.dataset.merchSaved;
            });
        });
    }

    // Show Removing… while unpublished products are being deleted.
    document.body.addEventListener("htmx:beforeRequest", (evt) => {
        const btn = evt.detail.elt;
        if (!btn || !btn.matches || !btn.matches("[data-merch-discard]")) return;
        showMerchDiscarding(btn);
    });
    document.body.addEventListener("htmx:beforeRequest", (evt) => {
        const btn = evt.detail.elt;
        if (!btn || !btn.matches || !btn.matches("[data-merch-remove-product]")) return;
        const card = btn.closest("[data-merch-preview-card]");
        if (!card) return;
        card.classList.add("is-removing");
        const slide = card.querySelector("[data-merch-slide].is-active") || card;
        const shot = slide.querySelector(".merch-card-shot");
        if (shot) {
            shot.classList.add("merch-image-loading");
            shot.setAttribute("role", "status");
            shot.innerHTML = '<span class="merch-loading-text"><span class="research-pitch-modal-spinner merch-spinner is-small" aria-hidden="true"></span><span class="merch-option-meta">Removing…</span></span>';
        }
        card.querySelectorAll("[data-merch-review-color]").forEach((input) => { input.disabled = true; });
    });

    // Show the publishing loader while the request that starts it is still running.
    document.body.addEventListener("htmx:beforeRequest", (evt) => {
        const btn = evt.detail.elt;
        if (!btn || !btn.matches || !btn.matches("[data-merch-send]")) return;
        const card = btn.closest(".publish-shopify-card") || document.getElementById("merch-image-card");
        const body = card && card.querySelector(".publish-shopify-body");
        if (!body || body.querySelector(".merch-publishing")) return;
        body.querySelectorAll(".merch-card-error").forEach((el) => el.remove());
        const loader = document.createElement("div");
        loader.className = "merch-publishing";
        loader.setAttribute("role", "status");
        loader.innerHTML = '<span class="research-pitch-modal-spinner merch-spinner" aria-hidden="true"></span>'
            + '<span class="merch-publishing-text"><span class="merch-loading-title">Publishing to Shopify…</span></span>';
        body.prepend(loader);
        const actions = body.querySelector(".merch-review-actions");
        if (actions) actions.hidden = true;
        btn.disabled = true;
    });

    ["htmx:responseError", "htmx:sendError", "htmx:timeout"].forEach((type) => document.body.addEventListener(type, (evt) => {
        const path = String(evt.detail?.pathInfo?.requestPath || "");
        const card = document.getElementById("merch-image-card");
        if (evt.detail.elt && evt.detail.elt.matches && evt.detail.elt.matches("[data-merch-discard]")) restoreMerchDiscarding();
        const body = card && card.querySelector(".publish-shopify-body");
        if (!body || !path.startsWith("/ui/merch/") || path.includes("/ui/merch/update")) return;
        if (evt.detail.elt === card) return;
        body.querySelectorAll(".merch-publishing, .merch-card-error").forEach((el) => el.remove());
        body.querySelectorAll(".merch-review-actions[hidden]").forEach((el) => { el.hidden = false; });
        const error = document.createElement("p");
        error.className = "merch-error merch-card-error";
        error.setAttribute("role", "alert");
        const status = evt.detail.xhr && evt.detail.xhr.status;
        error.textContent = status ? `The merch request failed (${status}). Try again.` : "The merch request could not reach the server. Try again.";
        body.prepend(error);
    }));

    // Keep the merch loader animating smoothly between polls.
    document.body.addEventListener("htmx:beforeSwap", (evt) => {
        const card = evt.detail.target;
        const loader = card && card.id === "merch-image-card" && card.querySelector(".merch-image-loading:not(.merch-removing-frame)");
        if (!loader || !evt.detail.shouldSwap) return;
        const next = new DOMParser().parseFromString(evt.detail.serverResponse || "", "text/html");
        const title = next.querySelector(".merch-image-loading .merch-loading-title");
        if (!title) return;
        loader.querySelector(".merch-loading-title").textContent = title.textContent;
        evt.detail.shouldSwap = false;
    });

    document.body.addEventListener("htmx:afterSwap", (evt) => {
        const path = String(evt.detail?.pathInfo?.requestPath || evt.detail?.xhr?.responseURL || "");
        if (path.includes("/ui/merch-setup")) syncMerchPricing(document.querySelector("form.merch-editor"));
        if (path.includes("/ui/merch/") && path.includes("/catalog")) {
            syncMerchPicker(document.querySelector("[data-merch-picker]"));
        }
        if (path.includes("/ui/merch/") && !path.includes("/ui/merch/update")) return;
        const overlay = document.getElementById("publish-run-overlay");
        if (overlay) overlay.hidden = true;
        document.body.classList.remove("publish-run-open");
    });

    // After TikTok reconnects during publishing, continue the upload automatically.
    function resumeTikTokPublishAfterReconnect() {
        const params = new URLSearchParams(window.location.search);
        if (params.get("tiktok_publish") !== "resume") return;
        if (!document.getElementById("publish-run-overlay")) return;
        params.delete("tiktok_publish");
        const query = params.toString();
        const cleanUrl = window.location.pathname + (query ? `?${query}` : "") + window.location.hash;
        if (window.history && window.history.replaceState) {
            window.history.replaceState(window.history.state, "", cleanUrl);
        }
        if (window.startPublishAuthorize) {
            runSocialPublishAll(document.getElementById("publish-social-btn"), { resumed: true });
        }
    }

    if (document.readyState === "loading") {
        document.addEventListener("DOMContentLoaded", resumeTikTokPublishAfterReconnect);
    } else {
        resumeTikTokPublishAfterReconnect();
    }

    if (document.readyState === "loading") {
        document.addEventListener("DOMContentLoaded", () => {
            syncTopBusyBar();
            resumeMockupSearchIfNeeded();
            resumeScriptGenerationIfNeeded();
        });
    } else {
        syncTopBusyBar();
        resumeMockupSearchIfNeeded();
        resumeScriptGenerationIfNeeded();
    }
    document.body.addEventListener("htmx:afterSwap", (evt) => {
        syncTopBusyBar();
        const target = evt.detail && evt.detail.target;
        if (!target) return;
        if (target.id === "workspace" || (target.querySelector && target.querySelector("#research-mockup-btn"))) {
            resumeMockupSearchIfNeeded();
            resumeScriptGenerationIfNeeded();
        }
    });
})();

window.dashboardMetricsLoadFailed = function (section) {
    if (!section || section.id !== "dashboard-channel-metrics") return;
    const url = section.getAttribute("hx-get") || "/ui/dashboard/channel-metrics?timeframe=24h";
    const status = section.querySelector(".dashboard-metrics-status");
    if (status) {
        status.textContent = "Metrics unavailable";
    }
    section.querySelectorAll(".dashboard-metric-card").forEach((card) => {
        card.classList.remove("is-loading");
        card.setAttribute("aria-busy", "false");
        const subtitle = card.querySelector("h3 + span");
        if (subtitle) subtitle.textContent = "Could not load metrics";
        card.querySelectorAll(".dashboard-skeleton").forEach((placeholder, index) => {
            if (index < 3 && placeholder.parentElement && placeholder.parentElement.querySelector(".muted")) {
                const value = document.createElement("div");
                value.style.fontSize = "var(--fs-stat)";
                value.style.fontWeight = "800";
                value.style.color = "var(--text)";
                value.style.lineHeight = "1";
                value.textContent = "—";
                placeholder.replaceWith(value);
                return;
            }
            if (index === 3) {
                const retry = document.createElement("button");
                retry.type = "button";
                retry.className = "btn btn-outline btn-sm";
                retry.textContent = "Retry";
                retry.setAttribute("hx-get", url);
                retry.setAttribute("hx-target", "#dashboard-channel-metrics");
                retry.setAttribute("hx-swap", "outerHTML");
                placeholder.replaceWith(retry);
                if (window.htmx) window.htmx.process(retry);
                return;
            }
            placeholder.remove();
        });
    });
};

// Loading placeholder while the next page is on its way, so a click responds at once.
// Each page has its own (partials/page_skeletons.html), laid out like the real one.
(function () {
    const PAGES = {
        "/": "dashboard", "/trend-research": "research", "/studio": "studio", "/agent-m": "agent-m",
        "/tasks": "tasks", "/tasks-schedule": "tasks", "/episodes": "episodes", "/characters": "characters",
        "/suggestions": "suggestions", "/newsletter": "newsletter", "/merch-products": "merch-products", "/settings": "settings", "/credits": "credits", "/notifications": "notifications",
    };
        const STUDIO_STAGES = { 1: "studio-pitch", 2: "studio-script", 3: "studio-video", 4: "studio-publish", 5: "studio-video" };
    const MENU = { "research": "/trend-research", "studio": "/studio", "record": "/episodes" };
    let timer = null;
    let restore = null;

    function skeletonFor(url) {
        if (/^\/episodes\/[^/]+$/.test(url.pathname)) return "record";
        if (url.pathname === "/studio") return STUDIO_STAGES[url.searchParams.get("stage")] || "studio";
        return PAGES[url.pathname];
    }

    function reset() {
        clearTimeout(timer);
        document.querySelectorAll(".page-loading").forEach((el) => el.remove());
        document.querySelectorAll(".is-page-loading").forEach((el) => el.classList.remove("is-page-loading"));
        if (restore) restore();
        restore = null;
    }

    function show(name) {
        const body = document.querySelector(".app-content-body");
        const template = document.getElementById("skeleton-" + name);
        if (!body || !template) return;
        const holder = document.createElement("div");
        holder.className = "page-loading";
        holder.setAttribute("aria-busy", "true");
        holder.appendChild(template.content.cloneNode(true));

        // Match the target page's outer spacing and highlight its menu item.
        const wasStudio = body.classList.contains("app-content-body-studio");
        const active = document.querySelector(".site-nav .nav-link.active");
        const path = MENU[name.startsWith("studio") ? "studio" : name];
        const next = document.querySelector('.site-nav .nav-link[href^="' + (path || (name === "dashboard" ? "/" : "/" + name)) + '"]');
        body.classList.toggle("app-content-body-studio", name === "research" || name.startsWith("studio"));
        if (active) active.classList.remove("active");
        if (next) next.classList.add("active");
        restore = () => {
            body.classList.toggle("app-content-body-studio", wasStudio);
            if (next) next.classList.remove("active");
            if (active) active.classList.add("active");
        };

        body.appendChild(holder);
        body.classList.add("is-page-loading");
        window.scrollTo(0, 0);
    }

    // window, not document: every other click handler has had its chance to cancel.
    window.addEventListener("click", (event) => {
        if (event.defaultPrevented || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
        const link = event.target.closest && event.target.closest("a[href]");
        if (!link || link.target || link.hasAttribute("download") || link.hasAttribute("hx-get")) return;
        const url = new URL(link.href, location.href);
        if (url.origin !== location.origin) return;
        if (url.hash && url.pathname === location.pathname && url.search === location.search) return;
        const name = skeletonFor(url);
        if (!name) return;
        reset();
        // Skipped when the page arrives almost immediately, to avoid a flash.
        timer = setTimeout(() => show(name), 100);
    });

    // Back/forward can restore this page exactly as it was left.
    window.addEventListener("pageshow", (event) => { if (event.persisted) reset(); });

    let suggestionsSearchTimer = 0;
    function syncSuggestionsClear(form) {
        const clear = form && form.querySelector("[data-suggestions-clear]");
        if (!clear) return;
        const q = (form.querySelector("[name='q']") || {}).value || "";
        const category = (form.querySelector("[name='category']") || {}).value || "";
        const status = (form.querySelector("[name='status']") || {}).value || "";
        const sort = (form.querySelector("[name='sort']") || {}).value || "newest";
        clear.hidden = !(q.trim() || category || status || (sort && sort !== "newest"));
    }

    function runSuggestionsSearch(input) {
        const form = input && input.form;
        if (!form || typeof htmx === "undefined") return;
        const params = new URLSearchParams(new FormData(form));
        params.set("page", "1");
        const query = params.toString();
        syncSuggestionsClear(form);
        htmx.ajax("GET", `/suggestions/list?${query}`, {
            target: "#suggestions-panel",
            swap: "outerHTML",
        });
        history.replaceState({}, "", `/suggestions?${query}`);
    }

    document.addEventListener("input", (event) => {
        const input = event.target.closest && event.target.closest("[data-suggestions-search]");
        if (!input) return;
        window.clearTimeout(suggestionsSearchTimer);
        suggestionsSearchTimer = window.setTimeout(() => runSuggestionsSearch(input), 220);
    });
    document.addEventListener("search", (event) => {
        const input = event.target.closest && event.target.closest("[data-suggestions-search]");
        if (!input) return;
        window.clearTimeout(suggestionsSearchTimer);
        runSuggestionsSearch(input);
    });
})();

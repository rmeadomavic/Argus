/* Argus Dashboard — Settings Tab Controller */

(function () {
    "use strict";

    var activeSection = "general";
    var PORT_MIN = 1;
    var PORT_MAX = 65535;
    var schema = null;
    var baseline = null;
    var loading = false;
    var saving = false;
    var needsReadback = false;

    function changes() {
        var current = collectConfig();
        var diff = {};
        if (baseline) FIELD_MAP.forEach(function (field) {
            var group = field.section, key = field.key;
            if (current[group] && baseline[group] && current[group][key] !== baseline[group][key]) {
                if (!diff[group]) diff[group] = {};
                diff[group][key] = current[group][key];
            }
        });
        return diff;
    }

    function updateState() {
        var dirty = Object.keys(changes()).length > 0;
        var busy = loading || saving;
        document.getElementById("settings-state").textContent =
            loading ? "Loading settings…" : saving ? "Saving…" : !baseline || needsReadback ? "Reload required" :
            dirty ? "Unsaved changes" : "Up to date";
        document.getElementById("btn-settings-apply").disabled = busy || needsReadback || !dirty;
        document.querySelectorAll("#tab-settings .settings-content input, #tab-settings .settings-content select, #btn-apply-wifi")
            .forEach(function (el) { el.disabled = busy || needsReadback || !baseline; });
        ["btn-settings-reset", "btn-config-import", "btn-restore-backup", "btn-factory-reset"].forEach(function (id) {
            var el = document.getElementById(id);
            if (el) el.disabled = busy || (needsReadback && id !== "btn-settings-reset");
        });
    }

    function requireReadback(title) {
        needsReadback = true;
        showSaveWarnings(["The file may have changed. Copy any pending edits, then reload before retrying."], title, "alert");
    }

    // Merged behavior: preserve Kismet port bounds while using schema-driven field mappings.
    // Schema-driven settings map: one source of truth for form IDs <-> config keys.
    var FIELD_MAP = [
        { id: "cfg-hostname", section: "general", key: "hostname" },
        { id: "cfg-callsign", section: "general", key: "callsign" },
        { id: "cfg-apn", section: "lte", key: "apn" },
        { id: "cfg-gps-port", section: "gps", key: "serial_port" },
        { id: "cfg-gps-baud", section: "gps", key: "serial_baud" },
        { id: "cfg-kismet-port", section: "kismet", key: "port" },
        { id: "cfg-kismet-user", section: "kismet", key: "user" },
        { id: "cfg-kismet-pass", section: "kismet", key: "pass" },
        { id: "cfg-dash-port", section: "dashboard", key: "port" },
        { id: "cfg-dash-password", section: "dashboard", key: "password" },
        { id: "cfg-ts-enabled", section: "tailscale", key: "enabled" },
        { id: "cfg-pisugar-enabled", section: "pisugar", key: "enabled" },
        { id: "cfg-wifi-ssid", section: "wifi", key: "ssid" },
        { id: "cfg-wifi-pass", section: "wifi", key: "password" },
        { id: "cfg-wifi-country", section: "wifi", key: "country_code" }
    ];

    // ── Section Navigation ──────────────────────────────────

    function syncSections(tabs, activeName) {
        tabs.forEach(function (tab) {
            var isActive = tab.dataset.section === activeName;
            tab.classList.toggle("active", isActive);
            tab.setAttribute("aria-selected", isActive ? "true" : "false");
            tab.setAttribute("tabindex", isActive ? "0" : "-1");
        });

        document.querySelectorAll(".settings-section").forEach(function (section) {
            section.classList.remove("active");
        });

        var panel = document.getElementById("settings-" + activeName);
        if (panel) panel.classList.add("active");
    }

    function focusSectionByOffset(tabs, currentTab, offset) {
        var index = tabs.indexOf(currentTab);
        if (index < 0) return;
        var nextIndex = (index + offset + tabs.length) % tabs.length;
        tabs[nextIndex].focus();
        tabs[nextIndex].click();
    }

    function initSections() {
        var tabs = Array.from(document.querySelectorAll(".settings-nav-btn"));
        tabs.forEach(function (btn) {
            btn.addEventListener("click", function () {
                var target = this.dataset.section;
                syncSections(tabs, target);
                activeSection = target;
            });

            btn.addEventListener("keydown", function (e) {
                if (e.key === "ArrowDown" || e.key === "ArrowRight") {
                    e.preventDefault();
                    focusSectionByOffset(tabs, this, 1);
                } else if (e.key === "ArrowUp" || e.key === "ArrowLeft") {
                    e.preventDefault();
                    focusSectionByOffset(tabs, this, -1);
                } else if (e.key === "Home") {
                    e.preventDefault();
                    tabs[0].focus();
                    tabs[0].click();
                } else if (e.key === "End") {
                    e.preventDefault();
                    tabs[tabs.length - 1].focus();
                    tabs[tabs.length - 1].click();
                }
            });
        });

        syncSections(tabs, activeSection);
    }

    // ── Load Config into static form fields ─────────────────

    function loadConfig(retries) {
        loading = true;
        updateState();
        retries = retries === undefined ? 2 : retries;
        Promise.all([fetchSchema(), fetchConfig()])
            .then(function (results) {
                schema = results[0];
                populateForm(results[1]);
                baseline = collectConfig();
                needsReadback = false;
                loading = false;
                updateState();
                validateFieldMap();
            })
            .catch(function (err) {
                if (retries > 0) {
                    setTimeout(function () { loadConfig(retries - 1); }, 2000);
                } else {
                    loading = false;
                    baseline = null;
                    updateState();
                    window.ARGUS.showToast("Failed to load config: " + err.message, "error");
                }
            });
    }

    function fetchConfig() {
        return fetch("/api/config/full", {
            signal: AbortSignal.timeout ? AbortSignal.timeout(10000) : undefined
        })
            .then(function (r) {
                if (!r.ok) throw new Error("HTTP " + r.status);
                return r.json();
            });
    }

    function fetchSchema() {
        return fetch("/api/config/schema", {
            signal: AbortSignal.timeout ? AbortSignal.timeout(10000) : undefined
        })
            .then(function (r) {
                if (!r.ok) throw new Error("HTTP " + r.status);
                return r.json();
            });
    }

    function showSaveWarnings(items, title, roleOverride) {
        var box = document.getElementById("settings-save-warnings");
        box.replaceChildren();
        box.hidden = !items.length && !title;
        if (box.hidden) return;
        var isWarn = items.length > 0;
        box.dataset.level = isWarn ? "warn" : "ok";
        var role = roleOverride || (isWarn ? "alert" : "status");
        box.setAttribute("role", role);
        box.setAttribute("aria-live", role === "alert" ? "assertive" : "polite");
        var heading = document.createElement("strong");
        heading.textContent = title || "Review these settings";
        box.appendChild(heading);
        items.forEach(function (item) {
            var row = document.createElement("div");
            row.textContent = item;
            box.appendChild(row);
        });
    }

    function validateFieldMap() {
        if (!schema || !schema.sections) return;
        var unknown = [];
        FIELD_MAP.forEach(function (entry) {
            if (!schema.sections[entry.section] || !schema.sections[entry.section][entry.key]) {
                unknown.push(entry.section + "." + entry.key + " (mapped from #" + entry.id + ")");
            }
        });
        if (unknown.length) {
            showSaveWarnings(["UI mapping drift detected: " + unknown.join(", ")]);
        }
    }

    function populateForm(config) {
        FIELD_MAP.forEach(function (m) {
            var el = document.getElementById(m.id);
            if (!el) return;
            var section = config[m.section];
            if (!section) return;
            var val = section[m.key];
            if (val === undefined || val === null) return;

            if (el.type === "checkbox") {
                var normalized = String(val).trim().toLowerCase();
                el.checked = (val === true || normalized === "true" || normalized === "1" || normalized === "yes" || normalized === "on");
            } else {
                el.value = val;
            }
        });
    }

    // ── Collect form values back to config ──────────────────

    function collectConfig() {
        var config = {};
        FIELD_MAP.forEach(function (m) {
            var el = document.getElementById(m.id);
            if (!el) return;
            if (!config[m.section]) config[m.section] = {};

            if (el.type === "checkbox") {
                config[m.section][m.key] = el.checked ? "true" : "false";
            } else {
                config[m.section][m.key] = el.value;
            }
        });
        return config;
    }

    function validateDraft(config) {
        var errors = [];
        if (!config) return errors;
        if (config.general) {
            if (config.general.hostname !== undefined && !String(config.general.hostname).trim()) {
                errors.push("Hostname cannot be blank.");
            }
            if (config.general.callsign !== undefined && !String(config.general.callsign).trim()) {
                errors.push("Callsign cannot be blank.");
            }
        }
        [["kismet", "port", "Kismet port"], ["dashboard", "port", "Dashboard port"]].forEach(function (entry) {
            var sec = config[entry[0]];
            if (!sec || sec[entry[1]] === undefined || sec[entry[1]] === null) return;
            var raw = String(sec[entry[1]]).trim();
            var port = Number(raw);
            if (!raw || !Number.isInteger(port) || port < PORT_MIN || port > PORT_MAX) {
                errors.push(entry[2] + " must be an integer between " + PORT_MIN + " and " + PORT_MAX + ".");
            }
        });
        if (config.wifi && config.wifi.country_code !== undefined) {
            var cc = String(config.wifi.country_code).trim();
            if (cc && !/^[A-Za-z]{2}$/.test(cc)) {
                errors.push("WiFi country code must be a 2-letter ISO code (e.g. US).");
            }
        }
        return errors;
    }

    // ── Apply Config ────────────────────────────────────────

    function saveChanges(onSaved) {
        var config = changes();
        var draftErrors = validateDraft(config);
        if (draftErrors.length) {
            showSaveWarnings(draftErrors, "Changes rejected", "alert");
            return Promise.resolve(false);
        }
        if (!Object.keys(config).length) {
            if (onSaved) onSaved();
            return Promise.resolve(true);
        }

        saving = true;
        updateState();
        return fetch("/api/config/full", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(config)
        })
            .then(async function (response) {
                var data = await response.json();
                if (response.status === 400 || response.status === 422) {
                    showSaveWarnings([extractImportError(data, "Check your settings.")], "Changes rejected", "alert");
                    return false;
                }
                if (!response.ok || (data.status !== "ok" && data.status !== "warn")) {
                    throw new Error(extractImportError(data, "Unexpected response"));
                }
                var warnings = [].concat(data.skipped || [], data.validation_warnings || [],
                    data.validation_errors || []);
                if (data.restart_required && data.restart_required.length) {
                    warnings.push("Restart required for " + data.restart_required.join(", "));
                }
                showSaveWarnings(warnings, warnings.length ? "Saved with warnings" : "Settings saved", warnings.length ? "alert" : "status");
                loadConfig();
                if (onSaved) onSaved();
                return true;
            })
            .catch(function () {
                requireReadback("Save could not be confirmed");
                return false;
            })
            .finally(function () { saving = false; updateState(); });
    }

    function applyConfig() {
        saveChanges();
    }

    async function runRecovery(endpoint, confirmText, successTitle, ambiguousTitle) {
        if (!window.confirm(confirmText)) return;
        saving = true;
        updateState();
        try {
            var response = await fetch(endpoint, { method: "POST" });
            if (response.status >= 500) {
                requireReadback(ambiguousTitle);
                return;
            }
            var data = await response.json();
            if (!response.ok || (data.status !== "ok" && !data.ok && !data.success)) {
                showSaveWarnings([extractImportError(data, "HTTP " + response.status)], "Recovery failed", "alert");
                return;
            }
            showSaveWarnings([], successTitle, "status");
            loadConfig();
        } catch (err) {
            requireReadback(ambiguousTitle);
        } finally {
            saving = false;
            updateState();
        }
    }

    function restoreBackup() {
        runRecovery(
            "/api/config/restore-backup",
            "Restore the previous saved backup? Unsaved edits will be discarded.",
            "Restored previous backup",
            "Backup restore could not be confirmed"
        );
    }

    function factoryReset() {
        runRecovery(
            "/api/config/factory-reset",
            "Factory reset all configuration? This cannot be undone.",
            "Factory defaults restored",
            "Factory reset could not be confirmed"
        );
    }

    function applyWifi() {
        fetch("/api/wifi/apply", { method: "POST" })
            .then(function (r) { return r.json(); })
            .then(function (data) {
                if (data.status === "ok") {
                    window.ARGUS.showToast(data.detail, "success");
                } else {
                    window.ARGUS.showToast(data.detail || "WiFi apply failed", "error");
                }
            })
            .catch(function (err) {
                window.ARGUS.showToast("WiFi apply failed: " + err.message, "error");
            });
    }

    function restartLte() {
        fetch("/api/lte/restart", { method: "POST" })
            .then(function (r) {
                if (!r.ok) throw new Error("Not available");
                return r.json();
            })
            .then(function () {
                window.ARGUS.showToast("LTE modem restarting...", "success");
            })
            .catch(function () {
                window.ARGUS.showToast("Use terminal: sudo mmcli -m 0 --reset", "info");
            });
    }

    function exportConfig() {
        fetch("/api/config/export")
            .then(function (r) {
                if (!r.ok) throw new Error("Export failed");
                return r.blob();
            })
            .then(function (blob) {
                var url = URL.createObjectURL(blob);
                var a = document.createElement("a");
                a.href = url;
                a.download = "argus-config.json";
                a.click();
                URL.revokeObjectURL(url);
                window.ARGUS.showToast("Config exported", "success");
            })
            .catch(function (err) {
                window.ARGUS.showToast("Export failed: " + err.message, "error");
            });
    }

    function extractImportError(data, fallback) {
        if (!data) return fallback;
        var detail = data.detail || data.error || data.message;
        if (typeof detail === "string") return detail;
        if (detail && typeof detail === "object") {
            var parts = [];
            if (detail.message) parts.push(detail.message);
            if (Array.isArray(detail.errors) && detail.errors.length) {
                parts.push(detail.errors.join("; "));
            }
            if (Array.isArray(detail.warnings) && detail.warnings.length) {
                parts.push("Warnings: " + detail.warnings.join("; "));
            }
            if (parts.length) return parts.join(" ");
        }
        return fallback;
    }

    function importConfig() {
        var input = document.createElement("input");
        input.type = "file";
        input.accept = ".json,application/json";
        input.addEventListener("change", function () {
            if (!input.files || !input.files[0]) return;
            if (window.confirm("Import this file and replace matching settings? Unsaved edits will be discarded.")) {
                uploadConfigFile(input.files[0]);
            }
        });
        input.click();
    }

    async function uploadConfigFile(file) {
        var body = new FormData();
        body.append("file", file);
        saving = true;
        updateState();
        try {
            var response = await fetch("/api/config/import", {method: "POST", body: body});
            if (response.status >= 500) {
                requireReadback("Import could not be confirmed");
                return;
            }
            var data = await response.json();
            if (!response.ok || data.status !== "ok") {
                showSaveWarnings([extractImportError(data, "HTTP " + response.status)], "Import failed");
                return;
            }
            showSaveWarnings([].concat(data.skipped || [], data.validation_warnings || []), "Import complete");
            loadConfig();
        } catch (error) {
            requireReadback("Import could not be confirmed");
        } finally {
            saving = false;
            updateState();
        }
    }

    async function checkSavedSettings() {
        var button = document.getElementById("btn-config-check");
        button.disabled = true;
        try {
            var response = await fetch("/api/config/validate", {cache: "no-store"});
            var data = await response.json();
            if (!response.ok || typeof data.ok !== "boolean") throw new Error("Check unavailable");
            var items = [].concat(data.errors || [], data.warnings || []);
            showSaveWarnings(items, data.ok && !items.length ? "Saved settings passed validation" :
                "Review saved settings");
        } catch (error) {
            showSaveWarnings([error.message], "Could not check saved settings");
        } finally {
            button.disabled = false;
        }
    }

    // ── Init ────────────────────────────────────────────────

    document.addEventListener("DOMContentLoaded", function () {
        initSections();
        document.querySelector("#tab-settings .settings-content").addEventListener("input", updateState);
        updateState();

        // Bind buttons (matching HTML IDs)
        var applyBtn = document.getElementById("btn-settings-apply");
        if (applyBtn) applyBtn.addEventListener("click", applyConfig);

        var resetBtn = document.getElementById("btn-settings-reset");
        if (resetBtn) resetBtn.addEventListener("click", function () {
            if (Object.keys(changes()).length && !window.confirm("Discard unsaved changes?")) return;
            showSaveWarnings([]);
            loadConfig();
        });

        var restoreBtn = document.getElementById("btn-restore-backup");
        if (restoreBtn) restoreBtn.addEventListener("click", restoreBackup);

        var factoryBtn = document.getElementById("btn-factory-reset");
        if (factoryBtn) factoryBtn.addEventListener("click", factoryReset);

        var exportBtn = document.getElementById("btn-config-export");
        if (exportBtn) exportBtn.addEventListener("click", exportConfig);

        var importBtn = document.getElementById("btn-config-import");
        if (importBtn) importBtn.addEventListener("click", importConfig);

        document.getElementById("btn-config-check").addEventListener("click", checkSavedSettings);

        var lteBtn = document.getElementById("btn-restart-lte");
        if (lteBtn) lteBtn.addEventListener("click", restartLte);

        var wifiBtn = document.getElementById("btn-apply-wifi");
        if (wifiBtn) wifiBtn.addEventListener("click", function () {
            if (needsReadback || loading || saving) return;
            saveChanges(function () {
                setTimeout(applyWifi, 250);
            });
        });

        // Load config when settings tab is activated
        document.querySelectorAll(".tab").forEach(function (tab) {
            tab.addEventListener("click", function () {
                if (this.dataset.tab === "settings" && !loading && !saving && !Object.keys(changes()).length) {
                    loadConfig();
                }
            });
        });
    });

})();

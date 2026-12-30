"""Inventory the current direct message-sink calls and reviewed error builders.

These sinks accept HTML because some callers render buttons and server-escaped
metadata. Unknown arguments or assignments require a provenance review. Runtime
rendering tests separately verify that raw text stays inert and escaped titles
remain readable; this source inventory is not a general JavaScript dataflow check.
"""
import re
import unittest
from collections import Counter
from pathlib import Path

from js_lift import _skip_literal

REPO_ROOT = Path(__file__).resolve().parent.parent
JS_DIR = REPO_ROOT / "js"

SINK_FILES = [
    "common.js",
    "custom-nodes-manager.js",
    "model-manager.js",
    "node-usage-analyzer.js",
]

SINK_METHODS = r"showStatus|showMessage|showError|showSelection"

# Capture receivers so a new alias is reviewed instead of silently omitted.
CALL_RE = re.compile(
    r"(?<![\w$.])([\w$]+(?:\??\.[\w$]+)*)"
    rf"\??\.({SINK_METHODS})\("
)
SINK_CALL_RE = re.compile(
    rf"(?:\.(?:{SINK_METHODS})|\[\s*['\"](?:{SINK_METHODS})['\"]\s*\])"
    r"\s*(?:\?\.\s*)?\("
)


# Destructuring would hide calls from the receiver-based inventory.
DESTRUCTURE_RE = re.compile(
    r"(?:const|let|var)\s*\{[^}]*\b"
    rf"(?:{SINK_METHODS})"
    r"\b[^}]*\}"
)

SERVER_ESCAPED = "server-escaped"   # already display-ready; caller must NOT escape
RAW = "raw"                         # not display-ready; caller MUST escape
NO_DATA = "no-data"                 # no channel/registry value interpolated
FORWARDED = "forwarded"             # showError's own delegation; see HtmlByDesignSinkTest


def _argument(source: str, start: int) -> str:
    """Read a complete argument, including multiline templates."""
    depth = 1
    end = start
    while depth:
        skipped = _skip_literal(source, end)
        if skipped != end:
            end = skipped
            continue
        if source[end] == "(":
            depth += 1
        elif source[end] == ")":
            depth -= 1
        end += 1
    if source[end:end + 1] == ";":
        end += 1
    return re.sub(r"\s+", " ", source[start:end].strip())


def _call_sites():
    """Return (file, line, receiver, method, argument) for direct calls."""
    sites = []
    for name in SINK_FILES:
        source = (JS_DIR / name).read_text(encoding="utf-8")
        matches = list(CALL_RE.finditer(source))
        parsed = {match.end() for match in matches}
        for candidate in SINK_CALL_RE.finditer(source):
            if candidate.end() not in parsed:
                lineno = source.count("\n", 0, candidate.start()) + 1
                raise AssertionError(f"Unsupported message-sink call at {name}:{lineno}")
        for match in matches:
            lineno = source.count("\n", 0, match.start()) + 1
            sites.append((name, lineno, match.group(1), match.group(2),
                          _argument(source, match.end())))
    return sites


# ---------------------------------------------------------------------------
# THE REGISTRY. Keyed by (file, method, argument-source). Every showStatus and
# showMessage call site must appear here with a provenance verdict and a reason.
# ---------------------------------------------------------------------------
REGISTRY = {
    # --- custom-nodes-manager.js -------------------------------------------
    ("custom-nodes-manager.js", "showStatus",
     "prevViewRowsLength === 1 ? \"1 nodepack\" : `${prevViewRowsLength.toLocaleString()} nodepacks`);"):
        (NO_DATA, "a formatted row count"),
    ("custom-nodes-manager.js", "showStatus",
     "`Loading node mappings (${mode}) ...`);"):
        (NO_DATA, "`mode` is a datasrc-combo value chosen in the UI, not channel data"),
    ("custom-nodes-manager.js", "showStatus",
     "`${label} ${item.title} ...`);"):
        (SERVER_ESCAPED,
         "item.title comes from /customnode/getlist, where populate_markdown -> "
         "sanitize_tag has already escaped it; escaping again shows entities"),
    ("custom-nodes-manager.js", "showStatus",
     "`Checking dependencies of ${item.title} ...`);"):
        (SERVER_ESCAPED, "item.title, as in the status line of the install above"),
    ("custom-nodes-manager.js", "showStatus", "status);"):
        (SERVER_ESCAPED,
         "what the status line showed before the check of the dependencies, read back from it: "
         "one of the calls of this registry had set it"),
    ("custom-nodes-manager.js", "showStatus",
     "`${label} ${Object.keys(result).length} nodepack(s) successfully`);"):
        (NO_DATA, "a count of queue results"),
    ("custom-nodes-manager.js", "showStatus",
     "`Loading missing nodes (${mode}) ...`);"):
        (NO_DATA, "UI-chosen mode"),
    ("custom-nodes-manager.js", "showStatus",
     "`Loading workflow usage analysis ...`);"):
        (NO_DATA, "hardcoded"),
    ("custom-nodes-manager.js", "showStatus",
     "`Loading nodepacks (${mode}) ...`);"):
        (NO_DATA, "UI-chosen mode"),
    ("custom-nodes-manager.js", "showStatus", "\"Checking updates ...\");"):
        (NO_DATA, "hardcoded"),
    ("custom-nodes-manager.js", "showStatus",
     "`Checking updates (${sanitizeHTML(String(done_count))}/${sanitizeHTML(String(total_count))}) ...`);"):
        (RAW, "the counts come with the cm-check-update event, so this caller escapes them"),
    ("custom-nodes-manager.js", "showMessage",
     "`To apply the installed/updated/disabled/enabled nodepack, please restart "
     "ComfyUI. And refresh browser.`, \"red\");"):
        (NO_DATA, "hardcoded"),
    ("custom-nodes-manager.js", "showMessage", "\"\");"):
        (NO_DATA, "clears the banner"),

    # --- model-manager.js ---------------------------------------------------
    ("model-manager.js", "showStatus",
     "`${grid.viewRows.length.toLocaleString()} external models`);"):
        (NO_DATA, "a formatted row count"),
    ("model-manager.js", "showStatus", "`Install ${item.name} ...`);"):
        (SERVER_ESCAPED,
         "item.name comes from /externalmodel/getlist, where populate_markdown -> "
         "sanitize_tag has already escaped it. WI-112 added a caller escape here "
         "and it rendered '&lt;Flux&gt;' to the user; removing it is the fix"),
    ("model-manager.js", "showStatus",
     "`Install ${outcomes.length} models successfully`);"):
        (NO_DATA, "a count of the results that the installs of the page waited for"),
    ("model-manager.js", "showStatus", "`Loading external model list ...`);"):
        (NO_DATA, "hardcoded"),
    ("model-manager.js", "showMessage",
     "`To apply the installed model, please click the 'Refresh' button.`, \"red\")"):
        (NO_DATA, "hardcoded"),
    ("model-manager.js", "showMessage", "\"\");"):
        (NO_DATA, "clears the banner"),

    # --- node-usage-analyzer.js --------------------------------------------
    ("node-usage-analyzer.js", "showStatus",
     "`${grid.viewRows.length.toLocaleString()} installed packages`);"):
        (NO_DATA, "a formatted row count"),
    ("node-usage-analyzer.js", "showStatus",
     "`Install ${sanitizeHTML(String(item.name))} ...`);"):
        (RAW,
         "item.name is packKey (loadData sets `name: packKey`) — a raw dict key no "
         "server transform touches, so this caller escapes it. The ONLY raw-provenance "
         "showStatus caller in the four files"),
    ("node-usage-analyzer.js", "showStatus", "msg);"):
        (SERVER_ESCAPED,
         "uninstallNodes preserves the escaped title or escapes the raw name fallback; "
         "test_node_usage_escaping executes that path through the panel sink"),
    ("node-usage-analyzer.js", "showStatus",
     "`Uninstalled ${targets.length} nodepack(s) successfully`);"):
        (NO_DATA, "a count of targets"),
    ("node-usage-analyzer.js", "showStatus",
     "`Install ${Object.keys(result).length} models successfully`);"):
        (NO_DATA, "a count of queue results"),
    ("node-usage-analyzer.js", "showStatus",
     "`Uninstall ${Object.keys(result).length} nodepack(s) successfully`);"):
        (NO_DATA, "a count of queue results"),
    ("node-usage-analyzer.js", "showStatus", "`Analyzing node usage ...`);"):
        (NO_DATA, "hardcoded"),
    ("node-usage-analyzer.js", "showMessage",
     "`To apply the uninstalled nodepacks, please restart ComfyUI and refresh "
     "browser.`, \"red\");"):
        (NO_DATA, "hardcoded"),
    ("node-usage-analyzer.js", "showMessage",
     "`To apply the installed model, please click the 'Refresh' button.`, \"red\");"):
        (NO_DATA, "hardcoded"),
    ("node-usage-analyzer.js", "showMessage", "\"No workflows were found for analysis.\");"):
        (NO_DATA, "hardcoded"),
    ("node-usage-analyzer.js", "showMessage", "\"\");"):
        (NO_DATA, "clears the banner"),

    # --- showError's own delegation, in each of the three classes -----------
    # Not an application caller: this IS `showError(err) { this.showMessage(err,
    # "red"); }`. Whether `err` is display-ready is the showError CALLER's
    # responsibility, which HtmlByDesignSinkTest below enforces separately. It is
    # registered rather than pattern-excluded so that if showError ever stops
    # forwarding — or starts forwarding something else — this entry goes stale
    # and the guard says so.
    ("custom-nodes-manager.js", "showMessage", "err, \"red\");"):
        (FORWARDED, "showError delegation; err is escaped by the showError caller"),
    ("model-manager.js", "showMessage", "err, \"red\");"):
        (FORWARDED, "showError delegation; err is escaped by the showError caller"),
    ("node-usage-analyzer.js", "showMessage", "err, \"red\");"):
        (FORWARDED, "showError delegation; err is escaped by the showError caller"),
}

DISPLAY_READY_METHODS = ("showStatus", "showMessage")


class MessageSinkRegistryTest(unittest.TestCase):
    """The registry must account for every display-ready-sink call site."""

    @classmethod
    def setUpClass(cls):
        cls.sites = _call_sites()

    def test_every_caller_is_classified(self):
        """FAIL-CLOSED: an unregistered call site breaks the build."""
        observed = Counter((name, method, arg) for name, _, _, method, arg in self.sites
                           if method in DISPLAY_READY_METHODS)
        duplicates = {
            ('custom-nodes-manager.js', 'showStatus', '`Loading workflow usage analysis ...`);'),
            ('node-usage-analyzer.js', 'showMessage',
             '`To apply the uninstalled nodepacks, please restart ComfyUI and refresh browser.`, "red");'),
        }
        expected = Counter({key: 1 + (key in duplicates) for key in REGISTRY})
        self.assertEqual(observed, expected, 'Changed message calls require a provenance review')

    def test_no_sink_method_is_destructured_out_of_its_receiver(self):
        for name in SINK_FILES:
            source = (JS_DIR / name).read_text(encoding="utf-8")
            with self.subTest(file=name):
                self.assertEqual(
                    DESTRUCTURE_RE.findall(source), [],
                    "%s destructures a message-sink method out of its receiver. "
                    "The resulting bare calls are invisible to this guard; call "
                    "them through their receiver instead." % (name,),
                )

    def test_no_data_callers_interpolate_no_channel_value(self):
        # Interpolations are allowed, but only of things that cannot carry
        # channel/registry text: counts, lengths, and the UI-chosen mode.
        allowed = re.compile(
            r"^\$\{(?:[A-Za-z_.]*\.length|Object\.keys\([A-Za-z_.]+\)\.length"
            r"|[A-Za-z_.]+\.toLocaleString\(\)|mode|label"
            r"|[A-Za-z_.]*\.length\.toLocaleString\(\))\}$"
        )
        for (name, method, arg), (provenance, reason) in REGISTRY.items():
            if provenance != NO_DATA:
                continue
            for expr in re.findall(r"\$\{[^}]*\}", arg):
                with self.subTest(file=name, method=method, expr=expr):
                    self.assertRegex(
                        expr, allowed,
                        "%s %s is classified %s but interpolates %s, which is not a "
                        "count or a UI-chosen value. Re-classify it. Reason on file: %s"
                        % (name, method, NO_DATA, expr, reason),
                    )


class HtmlByDesignSinkTest(unittest.TestCase):
    """showSelection / showError render real markup and are NOT display-ready sinks."""

    @classmethod
    def setUpClass(cls):
        cls.sites = _call_sites()

    def test_show_selection_receives_no_channel_data(self):
        expected = {
            "custom-nodes-manager.js": [
                '"");',
                '"");',
                # Unknown labels in this builder have behavioral coverage.
                'list.join(""));',
            ],
            "model-manager.js": [
                '"");',
                '"");',
                '`<span>Selected <b>${selectedList.length}</b> models <button '
                'class="cmm-btn-install cm-ui-button" mode="install">Install</button>`);',
            ],
            "node-usage-analyzer.js": [
                '"");',
                '"");',
                '`<span>Selected <b>${selectedList.length}</b> packages (none can be uninstalled)</span>`);',
                '` <div class="nu-selected-buttons"> <span>Selected <b>${installedSelected.length}</b> '
                'installed packages</span> <button class="nu-btn-uninstall" mode="uninstall">'
                'Uninstall Selected</button> </div> `);',
            ],
        }
        actual = Counter((name, arg) for name, _, _, method, arg in self.sites if method == "showSelection")
        self.assertEqual(actual, Counter((name, arg) for name, args in expected.items() for arg in args))

    def test_show_error_arguments_are_escaped_or_literal(self):
        # showError forwards to showMessage, which does not escape, AND its
        # errorMsg is separately handed to ComfyUI-core show_message(). So every
        # non-literal argument must already be escaped at the call site.
        escaped = {
            "custom-nodes-manager.js": {
                '`Failed to get custom node mappings: ${sanitizeHTML(String(res.error))}`);',
                '`Failed to get workflow data: ${sanitizeHTML(String(result.error))}`);',
                'res.status === 403 && res.detail ? sanitizeHTML(res.detail) : "Failed to get nodepack list.");',
                'noAnswerReason(exception));',
            },
            "model-manager.js": {'noAnswerReason(exception));'},
            "node-usage-analyzer.js": {'sanitizeHTML(String(result.error)));'},
        }
        for name, lineno, _receiver, method, arg in self.sites:
            if method != "showError":
                continue
            is_literal = re.fullmatch(
                r'''(?:"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*')\s*\);''', arg,
            ) is not None
            # These direct arguments are checked by the per-file guards below.
            is_error_var = re.fullmatch(r"errorMsg\s*\);", arg) is not None
            with self.subTest(file=name, line=lineno, arg=arg):
                if is_literal or is_error_var:
                    continue
                self.assertIn(
                    arg, escaped.get(name, set()),
                    "%s:%d passes an unescaped non-literal into showError, which does "
                    "not escape and whose text also reaches core show_message()"
                    % (name, lineno),
                )

    def test_every_error_message_builder_escapes_its_server_text(self):
        common = {'errorMsg = "";'}
        queue_error = "errorMsg += sanitizeHTML(String(v)) + '\\n';"
        expected = {
            "custom-nodes-manager.js": common | {
                "errorMsg = `'${item.title}': ${sanitizeHTML(failure.reason)}\\n`;",
                "errorMsg = `Not found nodepack: ${hash}`;",
                queue_error,
            },
            "model-manager.js": common | {
                "errorMsg = `'${item.name}': ${sanitizeHTML(failure.reason)}\\n`;", queue_error,
            },
            "node-usage-analyzer.js": common | {
                "errorMsg = `'${sanitizeHTML(String(item.name))}': ${sanitizeHTML(failure.reason)}\\n`;", queue_error,
            },
            "common.js": common | {"errorMsg = `'${displayTitle}': ${sanitizeHTML(failure.reason)}\\n`;",
                                   "errorMsg = `Couldn't start the uninstall queue (HTTP ${startRes.status}). Nothing was uninstalled.\\n`;"},
        }
        mutations = re.compile(r"(?<![\w$.])errorMsg\s*(?:[+*/%&|^?-]*=(?!=)|\+\+|--)[^;]*;")
        for name, statements in expected.items():
            source = (JS_DIR / name).read_text(encoding="utf-8")
            actual = {re.sub(r"\s+", " ", match) for match in mutations.findall(source)}
            with self.subTest(file=name):
                self.assertEqual(actual, statements)


if __name__ == "__main__":
    unittest.main()

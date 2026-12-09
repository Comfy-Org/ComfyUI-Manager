/* Tests for the loadGraphData wrapper null guard (js/components-manager.js).
 *
 * Issue #1742: opening a workflow bookmark threw
 * `TypeError: Cannot read properties of null (reading 'extra')` from the
 * Manager's loadGraphData wrapper. The wrapper read `graphData.extra`
 * without checking that graphData itself exists, so a null/undefined
 * graph argument threw before the wrapped loader ever saw it.
 *
 * Harness: components-manager.js is a browser ES module (imports app/api
 * from ComfyUI core), so it cannot be required. The test lifts the REAL
 * wrapper block out of the shipped file (from `const loadGraphData` to
 * `export function set_component_policy`) and runs it against stubbed
 * app/getChangedVersion/policy/rpack_map — the same lift-and-stub shape
 * as tests/test_theme_class_token.cjs.
 */
const assert = require("node:assert");
const { describe, it } = require("node:test");
const fs = require("node:fs");
const path = require("node:path");

const SOURCE = fs.readFileSync(
	path.join(__dirname, "..", "js", "components-manager.js"),
	"utf8"
);

function extractWrapper(source) {
	const start = source.indexOf("const loadGraphData = app.loadGraphData;");
	assert.notEqual(start, -1, "wrapper block start not found");
	const end = source.indexOf("export function set_component_policy");
	assert.notEqual(end, -1, "wrapper block end not found");
	assert.ok(end > start, "wrapper block markers out of order");
	return source.slice(start, end);
}

function buildWrapper({ policy = "workflow", rpackMap = {}, changedVersions = null } = {}) {
	const calls = [];
	const app = {
		loadGraphData: async function (...args) {
			calls.push(args);
			return "original-result";
		},
	};
	const getChangedVersion = () => changedVersions;
	const chunk = extractWrapper(SOURCE);
	const factory = new Function(
		"app",
		"getChangedVersion",
		"current_component_policy",
		"rpack_map",
		`${chunk}\nreturn app.loadGraphData;`
	);
	const wrapped = factory(app, getChangedVersion, policy, rpackMap);
	return { app, calls, wrapped };
}

describe("loadGraphData wrapper null guard (#1742)", () => {
	it("passes a null graph through to the original loader instead of throwing", async () => {
		const { calls, wrapped } = buildWrapper();
		const result = await wrapped(null);
		assert.equal(result, "original-result");
		assert.equal(calls.length, 1);
		assert.equal(calls[0].length, 1);
		assert.equal(calls[0][0], null);
	});

	it("passes an undefined graph through to the original loader", async () => {
		const { calls, wrapped } = buildWrapper();
		const result = await wrapped(undefined);
		assert.equal(result, "original-result");
		assert.equal(calls.length, 1);
		assert.equal(calls[0][0], undefined);
	});

	it("passes a no-arg call through unchanged", async () => {
		const { calls, wrapped } = buildWrapper();
		const result = await wrapped();
		assert.equal(result, "original-result");
		assert.equal(calls.length, 1);
		assert.equal(calls[0].length, 0);
	});

	it("passes a graph with null extra through to the original loader", async () => {
		const { calls, wrapped } = buildWrapper();
		const graphData = { extra: null, nodes: [] };
		const result = await wrapped(graphData);
		assert.equal(result, "original-result");
		assert.equal(calls.length, 1);
		assert.strictEqual(calls[0][0], graphData);
	});

	it("still applies the component replacement for a real graph", async () => {
		const replacement = { version: "2.0.0", nodes: [] };
		const graphData = {
			extra: { groupNodes: { compA: { version: "1.0.0", nodes: [] } } },
			nodes: [],
		};
		const { calls, wrapped } = buildWrapper({
			policy: "mine",
			rpackMap: { compA: replacement },
			changedVersions: { compA: -1 },
		});
		const result = await wrapped(graphData);
		assert.equal(result, "original-result");
		assert.equal(calls.length, 1);
		assert.strictEqual(calls[0][0].extra.groupNodes.compA, replacement);
	});
});

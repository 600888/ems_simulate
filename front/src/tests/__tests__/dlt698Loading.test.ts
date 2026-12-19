/// <reference types="node" />
import { readFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { compileScript, parse } from "@vue/compiler-sfc";
import { ModuleKind, ScriptTarget, transpileModule } from "typescript";
import { createRenderer, nextTick, reactive } from "vue";
import { dlt698Api } from "@/api/dlt698Api";
import { defaultDlt698Config } from "@/utils/dlt698";
import type { Dlt698Result } from "@/types/dlt698";

jest.mock("vue-i18n", () => ({
  useI18n: () => ({ locale: { value: "en-US" } }),
}));
jest.mock("element-plus", () => ({ ElDialog: {} }));
jest.mock("@/api/http", () => ({
  getApiErrorMessage: (error: Error) => error.message,
}));
jest.mock("@/api/dlt698Api", () => ({
  dlt698Api: {
    status: jest.fn(),
    config: jest.fn(),
    points: jest.fn(),
    read: jest.fn(),
    operation: jest.fn(),
  },
}));

const renderer = createRenderer<any, any>({
  patchProp() {},
  insert() {},
  remove() {},
  createElement: () => ({}),
  createText: () => ({}),
  createComment: () => ({}),
  setText() {},
  setElementText() {},
  parentNode: () => null,
  nextSibling: () => null,
});
function loadComponent(name: string) {
  const filename = resolve(
    __dirname,
    `../../components/device/dlt698/${name}.vue`,
  );
  const { descriptor } = parse(readFileSync(filename, "utf8"), { filename });
  const script = compileScript(descriptor, { id: name });
  const { outputText } = transpileModule(script.content, {
    compilerOptions: {
      module: ModuleKind.CommonJS,
      target: ScriptTarget.ES2020,
    },
  });
  const componentModule = { exports: {} as any };
  new Function("require", "module", "exports", outputText)(
    (id: string) =>
      id.endsWith(".vue")
        ? {}
        : require(id.startsWith(".") ? resolve(dirname(filename), id) : id),
    componentModule,
    componentModule.exports,
  );
  return componentModule.exports.default;
}
const panel = loadComponent("Dlt698Panel");
const dialog = loadComponent("Dlt698PointDialog");
const cleanup: (() => void)[] = [];
function mount() {
  const props = reactive({
    channelId: 3,
    deviceName: "meter",
    role: "client",
    running: true,
  });
  return { state: mountComponent(panel, props), props };
}
function mountComponent(component: any, props: object, emit = jest.fn()) {
  let state: any;
  const app = renderer.createApp({
    setup() {
      state = component.setup(props, { expose() {}, emit });
      return () => null;
    },
  });
  app.mount({});
  cleanup.push(() => app.unmount());
  return state;
}
async function flush() {
  for (let i = 0; i < 8; i++) await Promise.resolve();
  await nextTick();
}
function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (error: Error) => void;
  const promise = new Promise<T>((yes, no) => {
    resolve = yes;
    reject = no;
  });
  return { promise, resolve, reject };
}
const point = {
  code: "frequency",
  oad: "200F0200",
  data_type: "UInt16",
  initial_value: { type: "UInt16", value: "5000" },
};
beforeEach(() => {
  jest.clearAllMocks();
  jest.mocked(dlt698Api.status).mockResolvedValue({
    available: true,
    state: "associated",
    sessions: [],
    security_backend: false,
    features: { get: { supported: true }, set: { supported: true } },
  });
  jest.mocked(dlt698Api.config).mockResolvedValue(defaultDlt698Config());
  jest.mocked(dlt698Api.points).mockResolvedValue([point] as any);
});
afterEach(() => cleanup.splice(0).forEach((dispose) => dispose()));

test("date-time editor keeps raw fields on load and sends edited Beijing time as UTC", async () => {
  const emit = jest.fn();
  const modelValue = {
    type: "DateTimeS",
    value: "2026-01-01T00:00:00",
    raw_fields: [7, 234, 1, 1, 0, 0, 0],
  };
  const state = mountComponent(
    loadComponent("Dlt698DataEditor"),
    { modelValue },
    emit,
  );
  expect(state.text.value).toBe("2026-01-01 08:00:00");
  expect(state.parsed.value).toEqual(modelValue);
  expect(emit).not.toHaveBeenCalledWith("update:modelValue", expect.anything());

  state.text.value = "2026-02-29 01:00:00";
  await nextTick();
  expect(state.parsed.value).toBeNull();
  state.text.value = "2026-01-01 01:15:30";
  await nextTick();
  expect(emit).toHaveBeenCalledWith("update:modelValue", {
    type: "DateTimeS",
    value: "2025-12-31T17:15:30",
  });
});

test("server access filters match the displayed tags before pagination", async () => {
  const props = reactive({
    role: "server",
    deviceName: "meter",
    points: [
      ...Array.from({ length: 11 }, (_, i) => ({
        ...point,
        code: `read${i}`,
        writable: false,
      })),
      { ...point, code: "write", writable: true },
      { ...point, code: "child", oad: "20000201", writable: true },
    ],
  });
  const state = mountComponent(loadComponent("Dlt698PointTable"), props);
  const codes = () => state.pageRows.value.map((p: typeof point) => p.code);
  state.page.value = 2;
  state.handleFilterChange({ access: ["writable"] });
  expect(state.page.value).toBe(1);
  expect(codes()).toEqual(["write"]);
  state.handleFilterChange({ access: ["writable", "inherited"] });
  expect(codes()).toEqual(["write", "child"]);
  state.handleFilterChange({ access: ["readOnly"] });
  expect(state.filteredPoints.value).toHaveLength(11);
  state.page.value = 2;
  expect(codes()).toEqual(["read10"]);
  state.handleFilterChange({ access: [] });
  expect(state.filteredPoints.value).toHaveLength(13);
  state.handleFilterChange({ access: ["inherited"] });
  props.role = "client";
  await nextTick();
  expect(state.filteredPoints.value).toHaveLength(13);
});

test("server parameters default to writable and only bind explicit valid methods", () => {
  const emit = jest.fn();
  const state = dialog.setup(
    { role: "server", modelValue: true },
    { expose() {}, emit },
  );
  const draft = state.draft.value;
  expect(draft.writable).toBe(true);
  draft.category = "variable";
  state.applyDefaultPermission();
  expect(draft.writable).toBe(false);
  draft.category = "parameter";
  state.applyDefaultPermission();
  expect(draft.writable).toBe(true);
  draft.code = draft.name = "target";
  draft.action_omd = "FFFF0101";
  state.save();
  expect(emit).not.toHaveBeenCalled();
  draft.action_omd = "ffff0100";
  state.save();
  expect(emit).toHaveBeenCalledWith(
    "save",
    expect.objectContaining({ action_omd: "FFFF0100" }),
  );
  draft.writable = false;
  state.save();
  expect(emit.mock.calls[1][1].action_omd).toBeUndefined();
});

test("standard SET permission is editable only where the catalog allows it", () => {
  const state = dialog.setup(
    {
      role: "server",
      modelValue: true,
      point: {
        ...point,
        standard: true,
        standard_writable: false,
        writable: false,
      },
    },
    { expose() {}, emit() {} },
  );
  expect(state.permissionLocked.value).toBe(true);
  state.draft.value.standard_writable = true;
  expect(state.permissionLocked.value).toBe(false);
  expect(state.draft.value.writable).toBe(false);
  state.index.value = 1;
  expect(state.permissionLocked.value).toBe(true);
});

test.each(["point", "batch", "operation"] as const)(
  "%s read owns its loading state even when there is just one target",
  async (source) => {
    const { state } = mount();
    await flush();
    const pending = deferred<any[]>();
    jest.mocked(dlt698Api.read).mockReturnValueOnce(pending.promise);
    const request = state.readPoints([point], source);
    expect(state.busy.value).toBe(true);
    expect(state.busyKind.value).toBe(`read-${source}`);
    expect(state.busyPointCode.value).toBe(
      source === "batch" ? "" : point.code,
    );
    await state.readPoints([point], "batch");
    expect(dlt698Api.read).toHaveBeenCalledTimes(1);
    expect(state.busyKind.value).toBe(`read-${source}`);
    pending.resolve([]);
    await request;
    expect(state.busy.value).toBe(false);
    expect(state.busyKind.value).toBe("");
    expect(state.busyPointCode.value).toBe("");
  },
);

test("a failed single read clears its loading state and retains the error", async () => {
  const { state } = mount();
  await flush();
  jest.mocked(dlt698Api.read).mockRejectedValueOnce(new Error("Read failed"));
  await state.readPoints([point], "point");
  expect(state.busy.value).toBe(false);
  expect(state.busyPointCode.value).toBe("");
  expect(state.workspaceError.value).toBe("Read failed");
});

test("batch reads publish progress and keep global result indexes across chunks", async () => {
  const { state } = mount();
  await flush();
  const rows = Array.from({ length: 33 }, (_, i) => ({
    ...point,
    code: `p${i}`,
  }));
  state.points.value = rows;
  const second = deferred<any[]>();
  const response = (start: number, size: number): Dlt698Result[] =>
    Array.from({ length: size }, (_, index) => ({
      index,
      oad: point.oad,
      kind: "data",
      data: { type: "UInt16", value: String(start + index) },
    }));
  jest
    .mocked(dlt698Api.read)
    .mockResolvedValueOnce(response(0, 16))
    .mockReturnValueOnce(second.promise)
    .mockResolvedValueOnce(response(32, 1));
  const request = state.readPoints(rows, "batch");
  await flush();
  expect(state.readProgress.value).toEqual({ current: 16, total: 33 });
  expect(state.points.value[15].last_good.value).toBe("15");
  expect(dlt698Api.read).toHaveBeenNthCalledWith(
    2,
    3,
    rows.slice(16, 32).map((p) => p.code),
    expect.anything(),
  );
  second.resolve(response(16, 16));
  await request;
  expect(state.readProgress.value.current).toBe(33);
  expect(state.readResults.value.map((r: any) => r.index)).toEqual(
    rows.map((_, i) => i),
  );
  expect(state.points.value[32].last_good.value).toBe("32");
  expect(state.busy.value).toBe(false);
});

test("cancelling a batch retains completed values and does not submit remaining chunks", async () => {
  const { state } = mount();
  await flush();
  const rows = Array.from({ length: 40 }, (_, i) => ({
    ...point,
    code: `p${i}`,
  }));
  state.points.value = rows;
  jest
    .mocked(dlt698Api.read)
    .mockResolvedValueOnce(
      rows.slice(0, 16).map((p, index) => ({
        index,
        oad: p.oad,
        kind: "data",
        data: { type: "UInt16", value: "42" },
      })) as any,
    )
    .mockImplementationOnce(
      (_id, _codes, signal) =>
        new Promise((_resolve, reject) => {
          signal!.addEventListener("abort", () =>
            reject(new Error("cancelled")),
          );
        }),
    );
  const request = state.readPoints(rows, "batch");
  await flush();
  state.cancelRead();
  await request;
  expect(dlt698Api.read).toHaveBeenCalledTimes(2);
  expect(state.readResults.value[0].kind).toBe("data");
  expect(state.readResults.value[16].kind).toBe("transport_error");
  expect(state.points.value[0].last_good.value).toBe("42");
  expect(state.busy.value).toBe(false);
});

test("inline SET owns only the edited point's saving state", async () => {
  const { state } = mount();
  await flush();
  const pending = deferred<any[]>();
  jest.mocked(dlt698Api.operation).mockReturnValueOnce(pending.promise);
  const request = state.setInlineValue(point, point.initial_value);
  expect(state.busyKind.value).toBe("point-value");
  expect(state.busyPointCode.value).toBe(point.code);
  pending.resolve([{ kind: "dar", dar: 0 }]);
  await request;
  expect(state.busyPointCode.value).toBe("");
});

test("a previous channel's completed read cannot clear the current channel's loading state", async () => {
  const { state, props } = mount();
  await flush();
  const old = deferred<any[]>(),
    current = deferred<any[]>();
  jest
    .mocked(dlt698Api.read)
    .mockReturnValueOnce(old.promise)
    .mockReturnValueOnce(current.promise);
  const previous = state.readPoints([point], "point");
  props.channelId = 4;
  await flush();
  const request = state.readPoints([point], "batch");
  old.resolve([]);
  await previous;
  expect(state.busyKind.value).toBe("read-batch");
  current.resolve([]);
  await request;
  expect(state.busy.value).toBe(false);
});

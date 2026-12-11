import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { compileScript, parse } from "@vue/compiler-sfc";
import { ModuleKind, ScriptTarget, transpileModule } from "typescript";
import { createRenderer, nextTick, reactive } from "vue";
import { getProtocolConfig, getSerialPorts } from "@/api/channelApi";

jest.mock("vue-i18n", () => ({ useI18n: () => ({ t: (key: string) => key }) }));
jest.mock("element-plus", () => ({}));
jest.mock("@element-plus/icons-vue", () => ({}));
jest.mock("@/api/channelApi", () => ({
  getProtocolConfig: jest.fn(),
  getSerialPorts: jest.fn(),
}));
jest.mock("@/api/deviceGroupApi", () => ({
  getAllDeviceGroups: jest.fn().mockResolvedValue([]),
}));
jest.mock("@/api/dlt698Api", () => ({}));
jest.mock("@/api/http", () => ({}));
jest.mock("@/utils/devicePointImport", () => ({}));

const filename = resolve(
  __dirname,
  "../../components/device/AddDeviceDialog.vue",
);
const { descriptor } = parse(readFileSync(filename, "utf8"), { filename });
const script = compileScript(descriptor, { id: "AddDeviceDialog" });
const { outputText } = transpileModule(script.content, {
  compilerOptions: { module: ModuleKind.CommonJS, target: ScriptTarget.ES2020 },
});
const compiled = { exports: {} as any };
new Function("require", "module", "exports", outputText)(
  (path: string) => (path.endsWith(".vue") ? {} : require(path)),
  compiled,
  compiled.exports,
);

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

test("the sidebar can mount a closed device dialog without requesting its form options", async () => {
  jest
    .mocked(getProtocolConfig)
    .mockResolvedValue({ protocols: [], conn_types: [] });
  jest.mocked(getSerialPorts).mockResolvedValue([]);
  const props = reactive({ visible: false });
  const app = renderer.createApp({
    setup() {
      compiled.exports.default.setup(props, { expose() {}, emit() {} });
      return () => null;
    },
  });
  app.mount({});
  try {
    await nextTick();
    expect(getProtocolConfig).not.toHaveBeenCalled();
    expect(getSerialPorts).not.toHaveBeenCalled();

    props.visible = true;
    await nextTick();
    expect(getProtocolConfig).toHaveBeenCalledTimes(1);
    expect(getSerialPorts).toHaveBeenCalledTimes(1);
  } finally {
    app.unmount();
  }
});

import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { compileScript, parse } from "@vue/compiler-sfc";
import { ModuleKind, ScriptTarget, transpileModule } from "typescript";
import { createRenderer, nextTick, reactive } from "vue";
import {
  createChannel,
  getChannel,
  getProtocolConfig,
  getSerialPorts,
} from "@/api/channelApi";
import { selectFirstProtocolForConnectionType } from "@/utils/channelEdit";
import { defaultDlt698Config } from "@/utils/dlt698";

jest.mock("vue-i18n", () => ({
  useI18n: () => ({ t: (key: string) => key, locale: { value: "zh-CN" } }),
}));
jest.mock("element-plus", () => ({}));
jest.mock("@element-plus/icons-vue", () => ({}));
jest.mock("@/api/channelApi", () => ({
  createChannel: jest.fn(),
  getChannel: jest.fn(),
  getProtocolConfig: jest.fn(),
  getSerialPorts: jest.fn(),
}));
jest.mock("@/api/deviceGroupApi", () => ({
  getAllDeviceGroups: jest.fn().mockResolvedValue([]),
}));
jest.mock("@/api/dlt698Api", () => ({
  dlt698Api: { importStandardPoints: jest.fn() },
}));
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

function mountDialog() {
  const props = reactive({ visible: false });
  let state: any;
  const app = renderer.createApp({
    setup() {
      state = compiled.exports.default.setup(props, { expose() {}, emit() {} });
      return () => null;
    },
  });
  app.mount({});
  return { app, state, props };
}

test("DL/T 698 uses the selected connection mode when saving the channel", async () => {
  const { app, state } = mountDialog();
  Object.defineProperty(globalThis, "window", {
    configurable: true,
    value: { setInterval },
  });
  try {
    jest.mocked(createChannel).mockResolvedValue({ channel_id: 7 });
    state.formRef.value = {
      validate: (cb: (valid: boolean) => Promise<void>) => cb(true),
    };
    Object.assign(state.form, {
      code: "meter",
      name: "meter",
      protocol_type: 8,
      com_port: "COM5",
      baud_rate: 9600,
      data_bits: 8,
      stop_bits: 1,
      parity: "E",
    });
    await nextTick();
    expect(state.dlt698Config.role).toBe("server");
    state.dlt698Config.server_address = "010147804870";
    const protocols = [
      { value: 8, label: "DL/T 698.45", conn_types: [0, 1, 2, 3] },
    ];
    for (const [mode, role] of [
      [3, "server"],
      [0, "client"],
      [2, "server"],
      [1, "client"],
    ] as const) {
      selectFirstProtocolForConnectionType(state.form, protocols, mode);
      await nextTick();
      await state.handleSubmit();
      expect(createChannel).toHaveBeenLastCalledWith(
        expect.objectContaining({
          protocol_type: 8,
          conn_type: mode,
          dlt698_config: expect.objectContaining({
            role,
            server_address: "010147804870",
          }),
        }),
      );
    }
  } finally {
    Reflect.deleteProperty(globalThis, "window");
    app.unmount();
  }
});

test("editing a DL/T 698 meter derives its role without resetting its address", async () => {
  const { app, state } = mountDialog();
  try {
    jest.mocked(getChannel).mockResolvedValue({
      id: 7,
      code: "meter",
      name: "meter",
      protocol_type: 8,
      conn_type: 3,
      rtu_addr: "1",
      timeout: 5000,
      enable: true,
      dlt698_config: { ...defaultDlt698Config(), server_address: "123456" },
    });
    await state.loadChannelData(7);
    expect(state.dlt698Config.role).toBe("server");
    state.form.conn_type = 0;
    await nextTick();
    expect(state.dlt698Config).toMatchObject({
      role: "client",
      server_address: "123456",
    });
  } finally {
    app.unmount();
  }
});

test("the sidebar can mount a closed device dialog without requesting its form options", async () => {
  jest
    .mocked(getProtocolConfig)
    .mockResolvedValue({ protocols: [], conn_types: [] });
  jest.mocked(getSerialPorts).mockResolvedValue([]);
  const { app, props } = mountDialog();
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

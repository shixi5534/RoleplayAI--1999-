import { useEffect, useMemo, useRef, useState } from "react";
import {
  ArrowRight,
  Check,
  Cloud,
  Cpu,
  Eye,
  EyeOff,
  Gauge,
  Globe2,
  HardDrive,
  KeyRound,
  LoaderCircle,
  RefreshCw,
  RotateCcw,
  Server,
  ShieldCheck,
  Sparkles,
  TestTube2,
  WandSparkles,
} from "lucide-react";
import type { LLMConfig, LLMOverride } from "../types";
import { fetchLlmModels, fetchOllamaModels, switchLlm, testLlm } from "../lib/api";
import { DrawerShell } from "./DrawerShell";

interface Props {
  config: LLMConfig | null;
  configLoading: boolean;
  override: LLMOverride | null;
  onApplyOverride: (override: LLMOverride | null, secret: string) => void;
  onConfigRefresh: () => Promise<void>;
  onNotify: (message: string, tone?: "info" | "success" | "error") => void;
  onClose: () => void;
}

type ProviderId = "openai" | "deepseek" | "ollama" | "mock";

interface ProviderMeta {
  id: ProviderId;
  label: string;
  latin: string;
  description: string;
  icon: typeof Cloud;
  tone: string;
}

const PROVIDERS: ProviderMeta[] = [
  {
    id: "openai",
    label: "OpenAI 兼容",
    latin: "OPENAI",
    description: "OpenAI 或自建兼容网关",
    icon: Cloud,
    tone: "violet",
  },
  {
    id: "deepseek",
    label: "DeepSeek",
    latin: "DEEPSEEK",
    description: "云端深度求索模型",
    icon: Sparkles,
    tone: "blue",
  },
  {
    id: "ollama",
    label: "本地 Ollama",
    latin: "LOCAL",
    description: "数据留在本机，不离开门",
    icon: HardDrive,
    tone: "green",
  },
  {
    id: "mock",
    label: "离线模拟",
    latin: "MOCK",
    description: "不联网的固定回复，供调试",
    icon: Cpu,
    tone: "slate",
  },
];

function providerLabel(provider: string): string {
  return PROVIDERS.find((item) => item.id === provider)?.label ?? provider;
}

function normalizeBase(value: string): string {
  return value.trim().replace(/\/+$/, "");
}

export function ModelDrawer({
  config,
  configLoading,
  override,
  onApplyOverride,
  onConfigRefresh,
  onNotify,
  onClose,
}: Props) {
  const initialProvider = (
    override?.provider ??
    (config && ["openai", "deepseek", "ollama", "mock"].includes(config.provider)
      ? config.provider
      : "openai")
  ) as ProviderId;
  const [provider, setProvider] = useState<ProviderId>(initialProvider);
  const [model, setModel] = useState(override?.model ?? config?.model ?? "");
  const [baseUrl, setBaseUrl] = useState(override?.base_url ?? config?.base_url ?? "");
  const [apiKey, setApiKey] = useState(override?.api_key ?? "");
  const [showKey, setShowKey] = useState(false);
  const [modelChoices, setModelChoices] = useState<string[]>(() =>
    config ? defaultChoicesFor(initialProvider, config) : [],
  );
  const [loadingModels, setLoadingModels] = useState(false);
  const [testing, setTesting] = useState(false);
  const [testResult, setTestResult] = useState<{ ok: boolean; detail: string } | null>(null);
  const modelReqRef = useRef(0);
  const testReqRef = useRef(0);
  const [switching, setSwitching] = useState(false);
  const [confirmGlobal, setConfirmGlobal] = useState(false);
  const [initialized, setInitialized] = useState(!!config || !!override);

  const seedFromConfig = () => {
    if (!config) return;
    const p = (["openai", "deepseek", "ollama", "mock"].includes(config.provider)
      ? config.provider
      : "openai") as ProviderId;
    setProvider(p);
    setModel(config.model);
    setBaseUrl(config.base_url);
    setModelChoices(defaultChoicesFor(p, config));
    setApiKey("");
    setTestResult(null);
    setConfirmGlobal(false);
  };

  useEffect(() => {
    if (!config || initialized) return;
    if (override) {
      setProvider((override.provider as ProviderId) ?? "openai");
      setModel(override.model ?? "");
      setBaseUrl(override.base_url ?? "");
      setApiKey(override.api_key ?? "");
      setModelChoices(defaultChoicesFor((override.provider as ProviderId) ?? "openai", config));
    } else {
      seedFromConfig();
    }
    setInitialized(true);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [config, initialized]);

  const isOverridden = !!override;
  const isMock = provider === "mock";
  const isLocal = provider === "ollama" || isMock;
  const sameAsServer =
    !!config &&
    provider === config.provider &&
    model.trim() === config.model &&
    normalizeBase(baseUrl) === normalizeBase(config.base_url);

  // 配置读取失败时，状态卡不再永远停在「读取中…」：在卡片原地给一个重试入口。
  const retryConfig = async () => {
    try {
      await onConfigRefresh();
    } catch (error) {
      onNotify(error instanceof Error ? error.message : "读取思考引擎配置失败", "error");
    }
  };

  const effectiveBase = useMemo(() => {
    if (isMock) return "";
    if (baseUrl.trim()) return baseUrl.trim();
    if (config && provider === config.provider) return config.base_url;
    if (config && (provider === "openai" || provider === "deepseek")) {
      return config.cloud_presets[provider]?.base_url ?? "";
    }
    if (provider === "ollama" && config) return `${config.ollama_default_url.replace(/\/$/, "")}/v1`;
    return "";
  }, [baseUrl, config, isMock, provider]);

  // A request's result is only applied if the draft it was issued for is still
  // the current one (switching provider/model mid-flight must not paint the old
  // provider's model list or "connection OK" banner onto the new draft).
  const draftStamp = `${provider}|${model}|${effectiveBase}|${apiKey}`;
  const draftStampRef = useRef(draftStamp);
  draftStampRef.current = draftStamp;

  const chooseProvider = (meta: ProviderMeta) => {
    setProvider(meta.id);
    setTestResult(null);
    setConfirmGlobal(false);
    if (!config) return;
    if (meta.id === "mock") {
      setModel("mock-model");
      setBaseUrl("");
      setModelChoices(["mock-model"]);
      return;
    }
    if (meta.id === "ollama") {
      const base = `${config.ollama_default_url.replace(/\/$/, "")}/v1`;
      setBaseUrl(base);
      const choices = defaultChoicesFor("ollama", config);
      setModelChoices(choices);
      setModel(choices[0] ?? "");
      return;
    }
    const preset = config.cloud_presets[meta.id];
    setBaseUrl(preset?.base_url ?? "");
    const choices = preset?.models?.length ? preset.models : defaultChoicesFor(meta.id, config);
    setModelChoices(choices);
    setModel(choices[0] ?? "");
    setApiKey(meta.id === config.provider ? apiKey : "");
  };

  const loadModels = async () => {
    if (isMock) return;
    const reqId = ++modelReqRef.current;
    const stamp = draftStampRef.current;
    setLoadingModels(true);
    try {
      if (provider === "ollama") {
        const [tags, compatible] = await Promise.all([
          fetchOllamaModels(),
          fetchLlmModels({ provider, base_url: effectiveBase, api_key: apiKey }).catch(() => null),
        ]);
        if (reqId !== modelReqRef.current || stamp !== draftStampRef.current) return;
        const choices = Array.from(new Set([...(tags.models ?? []), ...(compatible?.models ?? [])]));
        if (choices.length) {
          setModelChoices(choices);
          if (!model || !choices.includes(model)) setModel(choices[0]);
          setTestResult(null);
          onNotify(`找回了 ${choices.length} 个本地模型`, "success");
        } else {
          onNotify(tags.error || compatible?.detail || "Ollama 里还没有可用的模型", "info");
        }
      } else {
        const result = await fetchLlmModels({ provider, base_url: effectiveBase, api_key: apiKey });
        if (reqId !== modelReqRef.current || stamp !== draftStampRef.current) return;
        if (result.ok && result.models.length) {
          setModelChoices(result.models);
          if (!model || !result.models.includes(model)) setModel(result.models[0]);
          setTestResult(null);
          onNotify(`已获取 ${result.models.length} 个可用模型`, "success");
        } else {
          onNotify(result.detail || "没有获取到模型列表，可手动填写模型名", "info");
        }
      }
    } catch (error) {
      if (reqId !== modelReqRef.current || stamp !== draftStampRef.current) return;
      onNotify(error instanceof Error ? error.message : "获取模型列表失败", "error");
    } finally {
      if (reqId === modelReqRef.current) setLoadingModels(false);
    }
  };

  const validateDraft = (): boolean => {
    if (!model.trim()) {
      onNotify("请填写或选择一个模型", "error");
      return false;
    }
    if (!isMock && !isLocal && !apiKey.trim() && !(config && provider === config.provider && config.has_api_key && sameAsServerBase())) {
      onNotify("这个云端模型需要 API Key", "error");
      return false;
    }
    if (!isMock && !effectiveBase) {
      onNotify("请填写服务的 Base URL", "error");
      return false;
    }
    return true;
  };

  function sameAsServerBase(): boolean {
    return !!config && normalizeBase(effectiveBase) === normalizeBase(config.base_url);
  }

  const applyLocal = () => {
    if (!validateDraft()) return;
    const next: LLMOverride = {
      provider,
      model: model.trim(),
      base_url: isMock ? "" : effectiveBase,
    };
    if (sameAsServer && !apiKey.trim()) {
      onApplyOverride(null, "");
      onNotify("已回到服务端默认模型", "success");
      return;
    }
    onApplyOverride(next, apiKey.trim());
    onNotify("已为这个浏览器启用新模型，下一句开始生效", "success");
  };

  const runTest = async () => {
    if (!validateDraft()) return;
    if (isMock) {
      setTestResult({ ok: true, detail: "离线模拟无需联网，随时可用" });
      return;
    }
    setTesting(true);
    setTestResult(null);
    const stamp = draftStampRef.current;
    const testReq = ++testReqRef.current;
    try {
      const result = await testLlm({
        provider,
        model: model.trim(),
        base_url: effectiveBase,
        api_key: apiKey.trim(),
      });
      if (testReq !== testReqRef.current || stamp !== draftStampRef.current) return;
      setTestResult({ ok: result.ok, detail: result.detail || (result.ok ? "连接成功" : "连接失败") });
    } catch (error) {
      if (testReq !== testReqRef.current || stamp !== draftStampRef.current) return;
      setTestResult({ ok: false, detail: error instanceof Error ? error.message : "连接测试失败" });
    } finally {
      if (testReq === testReqRef.current) setTesting(false);
    }
  };

  const doSwitchGlobal = async () => {
    if (!confirmGlobal) {
      setConfirmGlobal(true);
      return;
    }
    if (!validateDraft()) return;
    if (!isMock && !isLocal && !apiKey.trim() && !(config && provider === config.provider && config.has_api_key)) {
      onNotify("写入服务端默认前，请填写 API Key（服务端只保存脱敏状态）", "error");
      return;
    }
    setSwitching(true);
    try {
      const result = await switchLlm({
        provider,
        model: model.trim(),
        base_url: effectiveBase,
        api_key: apiKey.trim(),
      });
      if (!result.ok) {
        onNotify(result.detail || "切换服务端模型失败", "error");
        return;
      }
      onApplyOverride(null, "");
      await onConfigRefresh();
      setConfirmGlobal(false);
      setInitialized(false);
      setApiKey("");
      onNotify("服务端默认模型已切换，并写入本机配置", "success");
    } catch (error) {
      onNotify(error instanceof Error ? error.message : "切换服务端模型失败", "error");
    } finally {
      setSwitching(false);
    }
  };

  return (
    <DrawerShell
      eyebrow="THE THINKING ENGINE · 思考引擎"
      title="为对话选一颗心"
      subtitle="云端、局域网或本机都可以。这里只改变思考的引擎，不改变她的灵魂。"
      icon={<Cpu size={22} />}
      size="xl"
      onClose={onClose}
    >
      <div className="model-layout">
        <aside className="model-status-column">
          <div className="current-engine-card">
            <div className="current-engine-top">
              <span className="eyebrow">CURRENTLY ANSWERING</span>
              <span className={`engine-state-dot ${isOverridden ? "is-override" : "is-default"}`} />
            </div>
            <small>{isOverridden ? "仅此浏览器 · 临时覆盖" : "服务端默认 · 全局共用"}</small>
            {/* 这张卡描述「此刻是谁在回答」，所以覆盖态读的是已生效的 override，
                而不是下面表单里还在改的草稿（model / provider 是输入框的 state）。 */}
            <h3>
              {isOverridden
                ? override?.model || "已覆盖"
                : config?.model || (configLoading ? "读取中…" : "未能读取配置")}
            </h3>
            <p>
              {isOverridden ? providerLabel(override?.provider ?? provider) : providerLabel(config?.provider ?? "")}
              {(isOverridden ? (override?.provider ?? provider) === "ollama" : !!config?.is_local)
                ? " · 本地"
                : " · 在线网关"}
            </p>
            <div className="current-engine-meta">
              <span>
                <i>endpoint</i>
                {isOverridden ? override?.base_url || "provider default" : config?.base_url || "—"}
              </span>
              <span>
                <i>key</i>
                {isOverridden ? "仅存于本标签页" : config?.has_api_key ? "服务端已配置" : "未配置"}
              </span>
              <span>
                <i>temperature</i>
                {config?.effective_temperature ?? "—"}
              </span>
            </div>
            {isOverridden && (
              <button type="button" className="btn-soft btn-sm current-reset-btn" onClick={() => onApplyOverride(null, "")}>
                <RotateCcw size={14} /> 回到服务端默认
              </button>
            )}
            {!isOverridden && !config && !configLoading && (
              <button type="button" className="btn-soft btn-sm current-reset-btn" onClick={() => void retryConfig()}>
                <RotateCcw size={14} /> 重新读取配置
              </button>
            )}
          </div>

          <div className="model-note-card">
            <ShieldCheck size={18} />
            <div>
              <h4>关于你的密钥</h4>
              <p>
                “仅本次使用”保存在当前标签页的会话存储中，关闭标签页即清除，不会写入服务器。
                “设为服务端默认”才会写入本机配置，供其他入口共用。
              </p>
            </div>
          </div>

          <div className="model-tech-card">
            <div>
              <Gauge size={15} />
              <span>当前默认生成参数</span>
            </div>
            <dl>
              <div>
                <dt>最大回复</dt>
                <dd>{config?.effective_max_tokens ?? "—"} tokens</dd>
              </div>
              <div>
                <dt>采样温度</dt>
                <dd>{config?.effective_temperature ?? "—"}</dd>
              </div>
            </dl>
          </div>
        </aside>

        <section className="model-form-column">
          <div className="model-step-heading">
            <span className="step-number">01</span>
            <div>
              <h3>选择接入方式</h3>
              <p>不确定选哪个？保持服务端默认通常就很好。</p>
            </div>
          </div>
          <div className="provider-grid" role="radiogroup" aria-label="模型提供方">
            {PROVIDERS.map((meta) => {
              const Icon = meta.icon;
              const selected = provider === meta.id;
              return (
                <button
                  key={meta.id}
                  type="button"
                  role="radio"
                  aria-checked={selected}
                  className={`provider-card tone-${meta.tone} ${selected ? "is-selected" : ""}`}
                  onClick={() => chooseProvider(meta)}
                >
                  <span className="provider-icon">
                    <Icon size={19} />
                  </span>
                  <span className="provider-copy">
                    <b>{meta.label}</b>
                    <small>{meta.description}</small>
                  </span>
                  <span className="provider-radio" aria-hidden="true">
                    {selected && <Check size={12} />}
                  </span>
                </button>
              );
            })}
          </div>

          <div className="model-step-heading model-step-second">
            <span className="step-number">02</span>
            <div>
              <h3>填写引擎的坐标</h3>
              <p>{isMock ? "模拟模式不需要任何配置，用于离线体验界面。" : "只用在这个浏览器时，无需改动服务端设置。"}</p>
            </div>
          </div>

          {configLoading ? (
            <div className="drawer-loading">
              <span className="l2d-orbit" />
              <p>正在读取引擎配置…</p>
            </div>
          ) : (
            <div className="model-fields">
              {!isMock && (
                <div className="form-field">
                  <label htmlFor="model-base-url">
                    Base URL <small>OpenAI 兼容协议的接入地址</small>
                  </label>
                  <div className="field-with-icon field-plain">
                    {isLocal ? <Server size={16} /> : <Globe2 size={16} />}
                    <input
                      id="model-base-url"
                      value={baseUrl}
                      onChange={(event) => {
                        setBaseUrl(event.target.value);
                        setTestResult(null);
                        setConfirmGlobal(false);
                      }}
                      placeholder={provider === "ollama" ? "http://localhost:11434/v1" : "https://…/v1"}
                      spellCheck={false}
                      autoComplete="off"
                    />
                  </div>
                </div>
              )}

              <div className="form-field">
                <label htmlFor="model-name">
                  模型名称 <small>{isMock ? "固定为 mock-model" : "可手动输入，也可从列表选择"}</small>
                </label>
                <div className="model-input-row">
                  <div className="field-with-icon field-plain">
                    <WandSparkles size={16} />
                    <input
                      id="model-name"
                      list="model-choices"
                      value={model}
                      onChange={(event) => {
                        setModel(event.target.value);
                        setTestResult(null);
                        setConfirmGlobal(false);
                      }}
                      placeholder="选择或输入模型名称"
                      disabled={isMock}
                      spellCheck={false}
                      autoComplete="off"
                    />
                    <datalist id="model-choices">
                      {modelChoices.map((choice) => (
                        <option key={choice} value={choice} />
                      ))}
                    </datalist>
                  </div>
                  {!isMock && (
                    <button
                      type="button"
                      className="btn-soft btn-icon-text"
                      onClick={() => void loadModels()}
                      disabled={loadingModels}
                      title="从服务端拉取可用模型"
                    >
                      {loadingModels ? <LoaderCircle size={15} className="spin" /> : <RefreshCw size={15} />}
                      拉取模型
                    </button>
                  )}
                </div>
              </div>

              {!isMock && (
                <div className="form-field">
                  <label htmlFor="model-api-key">
                    API Key
                    <small>
                      {isLocal
                        ? "本地 Ollama 可留空"
                        : config && provider === config.provider && config.has_api_key
                          ? "可留空，沿用服务端已配置的密钥"
                          : "仅保存在当前标签页"}
                    </small>
                  </label>
                  <div className="field-with-icon field-plain key-field">
                    <KeyRound size={16} />
                    <input
                      id="model-api-key"
                      type={showKey ? "text" : "password"}
                      value={apiKey}
                      onChange={(event) => {
                        setApiKey(event.target.value);
                        setTestResult(null);
                        setConfirmGlobal(false);
                      }}
                      placeholder={
                        isLocal
                          ? "无需填写"
                          : config && provider === config.provider && config.has_api_key
                            ? "••••••••••••  （沿用服务端密钥）"
                            : "sk-…"
                      }
                      autoComplete="new-password"
                      spellCheck={false}
                    />
                    <button
                      type="button"
                      className="field-eye"
                      onClick={() => setShowKey((value) => !value)}
                      aria-label={showKey ? "隐藏密钥" : "显示密钥"}
                      title={showKey ? "隐藏密钥" : "显示密钥"}
                    >
                      {showKey ? <EyeOff size={16} /> : <Eye size={16} />}
                    </button>
                  </div>
                </div>
              )}

              {testResult && (
                <div className={`test-result ${testResult.ok ? "is-success" : "is-error"}`} role="status">
                  <span>
                    {testResult.ok ? <Check size={15} /> : <TestTube2 size={15} />}
                  </span>
                  <div>
                    <b>{testResult.ok ? "连接成功，引擎回应了你" : "连接没有成功"}</b>
                    <p>{testResult.detail}</p>
                  </div>
                </div>
              )}

              {confirmGlobal && (
                <div className="global-confirm">
                  <div>
                    <b>写入服务端默认配置？</b>
                    <p>这会修改本机的模型接入设置，并让 QQ 等其他入口同步使用，直到你再次切换。</p>
                  </div>
                  <button type="button" className="btn-ghost btn-sm" onClick={() => setConfirmGlobal(false)}>
                    先不改
                  </button>
                  <button
                    type="button"
                    className="btn-primary btn-sm"
                    onClick={() => void doSwitchGlobal()}
                    disabled={switching}
                  >
                    {switching ? <LoaderCircle size={14} className="spin" /> : <Check size={14} />}
                    确认写入
                  </button>
                </div>
              )}

              <div className="model-actions">
                <button type="button" className="btn-soft" onClick={() => void runTest()} disabled={testing}>
                  {testing ? <LoaderCircle size={16} className="spin" /> : <TestTube2 size={16} />}
                  {testing ? "正在轻敲引擎…" : "测试连接"}
                </button>
                <span className="model-actions-spacer" />
                <button
                  type="button"
                  className="btn-ghost"
                  onClick={() => void doSwitchGlobal()}
                  disabled={switching}
                  title="写入本机配置，让其他入口共用"
                >
                  <Server size={15} /> 设为服务端默认
                </button>
                <button type="button" className="btn-primary" onClick={applyLocal}>
                  <ArrowRight size={16} /> 仅本次使用
                </button>
              </div>
              <p className="model-actions-footnote">
                只点击「仅本次使用」不会改写服务端配置；当前浏览器刷新后仍然记得选择，密钥则在关闭标签页后清除。
              </p>
            </div>
          )}
        </section>
      </div>
    </DrawerShell>
  );
}

function defaultChoicesFor(provider: ProviderId, config: LLMConfig): string[] {
  if (provider === "mock") return ["mock-model"];
  if (provider === "ollama") {
    return config.model && config.provider === "ollama"
      ? [config.model, ...config.default_ollama_models]
      : config.default_ollama_models;
  }
  const preset = config.cloud_presets[provider];
  if (preset?.models?.length) return preset.models;
  return config.provider === provider && config.model ? [config.model] : [];
}

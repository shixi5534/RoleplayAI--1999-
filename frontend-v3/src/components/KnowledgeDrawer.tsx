import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  BookOpenText,
  Check,
  ChevronRight,
  Database,
  ExternalLink,
  Eye,
  FileText,
  Globe2,
  Layers3,
  LoaderCircle,
  Search,
  Sparkles,
  Trash2,
  UploadCloud,
  X,
} from "lucide-react";
import type { KnowledgeChannel, KnowledgeDocument, SearchHit } from "../types";
import {
  fetchChannels,
  fetchChunks,
  fetchDocuments,
  fetchKnowledgeStats,
  removeDocument,
  saveChannels,
  searchKnowledge,
  uploadDocument,
  webIngest,
} from "../lib/api";
import { formatBytes, formatDate, primaryName } from "../lib/utils";
import { DrawerShell } from "./DrawerShell";

interface Props {
  characterId: string | null;
  characterName: string;
  onNotify: (message: string, tone?: "info" | "success" | "error") => void;
  onClose: () => void;
}

type Tab = "library" | "web" | "search";

const NS_LABELS: Record<string, string> = {
  docs: "通用文档",
  web: "联网采集",
  persona: "角色人设",
  profile: "人物画像",
  lore_wu_ming_zhe: "无名者 · 专属资料",
  "events:wu_ming_zhe": "无名者 · 事件记忆",
};

const TAB_ITEMS: Array<{ id: Tab; label: string; icon: typeof BookOpenText }> = [
  { id: "library", label: "资料馆", icon: Layers3 },
  { id: "web", label: "联网采集", icon: Globe2 },
  { id: "search", label: "检索试问", icon: Search },
];

function nsLabel(ns: string): string {
  return NS_LABELS[ns] ?? ns.replace(/^lore_/, "资料 · ").replace(/^events:/, "事件 · ");
}

function scoreLabel(score: number): string {
  if (score > 1) return score.toFixed(1);
  return `${Math.round(score * 100)}%`;
}

export function KnowledgeDrawer({ characterId, characterName, onNotify, onClose }: Props) {
  const [tab, setTab] = useState<Tab>("library");
  const [counts, setCounts] = useState<Record<string, number>>({});
  const [channels, setChannels] = useState<KnowledgeChannel[]>([]);
  // 通道元信息的首次加载中：此时 channels 还是空数组，不能当成「读不到配置」来报错。
  const [metaLoading, setMetaLoading] = useState(true);
  const [activeChannels, setActiveChannels] = useState<string[]>([]);
  const [savingChannel, setSavingChannel] = useState("");
  const [namespace, setNamespace] = useState<string>(
    characterId ? `lore_${characterId}` : "docs",
  );
  const [documents, setDocuments] = useState<KnowledgeDocument[]>([]);
  const [docsLoading, setDocsLoading] = useState(false);
  const [preview, setPreview] = useState<{
    doc: KnowledgeDocument;
    chunks: Array<{ text: string; meta?: Record<string, unknown> }>;
  } | null>(null);
  const [previewLoading, setPreviewLoading] = useState(false);
  const [previewLoadingDocId, setPreviewLoadingDocId] = useState<string | null>(null);
  const [previewLimit, setPreviewLimit] = useState(200);
  const [pendingDelete, setPendingDelete] = useState<string | null>(null);
  const [deletingId, setDeletingId] = useState<string | null>(null);
  const [uploading, setUploading] = useState(false);
  const [dragging, setDragging] = useState(false);
  const fileInputRef = useRef<HTMLInputElement>(null);
  const [docLimit, setDocLimit] = useState(24);

  const [webQuery, setWebQuery] = useState("");
  const [webMax, setWebMax] = useState(5);
  const [webBusy, setWebBusy] = useState(false);
  const [webResult, setWebResult] = useState<{
    stored: number;
    sources: Array<Record<string, unknown>>;
  } | null>(null);
  // 上传可能持续数秒；期间用户可以切换书库，所以回填列表时要读「此刻」的书库，
  // 而不是 handleFiles 被调用那一刻闭包里的。
  const namespaceRef = useRef(namespace);
  namespaceRef.current = namespace;
  // ── Race guards ────────────────────────────────────────────
  // Every list/preview load gets a monotonic id; a response is applied only if
  // it still belongs to the latest request (fast namespace switching, double
  // clicks, or a late preview response must never repaint the newer state).
  const docReqRef = useRef(0);
  const previewReqRef = useRef(0);
  const previewAbortRef = useRef<AbortController | null>(null);
  const pendingDeleteTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  const [searchQuery, setSearchQuery] = useState("");
  const [searchNs, setSearchNs] = useState<string>(characterId ? `lore_${characterId}` : "");
  const [searchBusy, setSearchBusy] = useState(false);
  const [searchHits, setSearchHits] = useState<SearchHit[] | null>(null);

  const nsOptions = useMemo(() => {
    const keys = Object.keys(counts);
    if (!keys.includes("docs")) keys.push("docs");
    return keys
      .filter((key) => !key.startsWith("__"))
      .sort((a, b) => {
        const priority = (name: string) =>
          name === "docs" ? 0 : name === `lore_${characterId}` ? 1 : name === "web" ? 4 : 3;
        return priority(a) - priority(b) || (counts[b] ?? 0) - (counts[a] ?? 0);
      });
  }, [counts, characterId]);

  const totalEntries = useMemo(
    () => Object.values(counts).reduce((sum, value) => sum + (Number(value) || 0), 0),
    [counts],
  );
  const enabledChannels = useMemo(
    () => channels.filter((channel) => activeChannels.includes(channel.name)),
    [channels, activeChannels],
  );

  const loadDocuments = useCallback(async (ns: string) => {
    const reqId = ++docReqRef.current;
    setDocsLoading(true);
    try {
      const result = await fetchDocuments(ns);
      if (reqId !== docReqRef.current) return;
      setDocuments(result.documents);
      setDocLimit(24);
    } catch (error) {
      if (reqId !== docReqRef.current) return;
      // Keep whatever was already on screen: an empty list plus "this library
      // is empty" would read as data loss when the request merely failed.
      onNotify(error instanceof Error ? error.message : "读取文档列表失败", "error");
    } finally {
      if (reqId === docReqRef.current) setDocsLoading(false);
    }
  }, [onNotify]);

  const refreshMeta = useCallback(async () => {
    setMetaLoading(true);
    try {
      const [stats, channelData] = await Promise.all([fetchKnowledgeStats(), fetchChannels()]);
      setCounts(stats.counts);
      setChannels(channelData.channels);
      setActiveChannels(channelData.active);
    } catch (error) {
      onNotify(error instanceof Error ? error.message : "读取知识库状态失败", "error");
    } finally {
      setMetaLoading(false);
    }
  }, [onNotify]);

  useEffect(() => {
    void refreshMeta();
  }, [refreshMeta]);

  useEffect(() => {
    void loadDocuments(namespace);
    previewReqRef.current += 1;
    previewAbortRef.current?.abort();
    previewAbortRef.current = null;
    setPreview(null);
    setPendingDelete(null);
    setPreviewLoadingDocId(null);
  }, [namespace, loadDocuments]);

  const toggleChannel = async (channel: KnowledgeChannel) => {
    if (!channel.available) {
      onNotify(channel.note || "这个知识通道当前未就绪", "info");
      return;
    }
    // Serialise channel writes: a second click while the first PUT is in flight
    // would send a stale snapshot and silently undo the first toggle.
    if (savingChannel) return;
    const next = activeChannels.includes(channel.name)
      ? activeChannels.filter((name) => name !== channel.name)
      : [...activeChannels, channel.name];
    setSavingChannel(channel.name);
    try {
      const result = await saveChannels(next);
      setChannels(result.channels);
      setActiveChannels(result.active);
      const nowOn = result.active.includes(channel.name);
      onNotify(`${channel.label}已${nowOn ? "启用" : "关闭"}，下一轮对话立即生效`, "success");
    } catch (error) {
      onNotify(error instanceof Error ? error.message : "更新通道失败", "error");
    } finally {
      setSavingChannel("");
    }
  };

  const handleFiles = async (fileList: FileList | File[]) => {
    const files = Array.from(fileList);
    if (!files.length || uploading) return;
    // 文件进入的是用户放下它时选中的书库；列表则按刷新那一刻的书库重载。
    const uploadNs = namespaceRef.current;
    for (const file of files) {
      if (file.size > 64 * 1024 * 1024) {
        onNotify(`${file.name} 超过 64 MB 上限`, "error");
        continue;
      }
      setUploading(true);
      try {
        const result = await uploadDocument(file, uploadNs);
        onNotify(`《${result.title}》已收入资料馆，共 ${result.stored} 个片段`, "success");
        await Promise.all([loadDocuments(namespaceRef.current), refreshMeta()]);
      } catch (error) {
        onNotify(error instanceof Error ? error.message : `《${file.name}》上传失败`, "error");
      } finally {
        setUploading(false);
      }
    }
    if (fileInputRef.current) fileInputRef.current.value = "";
  };

  const closePreview = () => {
    previewReqRef.current += 1;
    previewAbortRef.current?.abort();
    previewAbortRef.current = null;
    setPreviewLoading(false);
    setPreviewLoadingDocId(null);
    setPreview(null);
  };

  const openPreview = async (doc: KnowledgeDocument) => {
    if (preview?.doc.doc_id === doc.doc_id) {
      closePreview();
      return;
    }
    // Switching documents: cancel the previous request and tag this one, so a
    // slow response for document A can never be painted under document B.
    previewAbortRef.current?.abort();
    const reqId = ++previewReqRef.current;
    const controller = new AbortController();
    previewAbortRef.current = controller;
    setPreview(null);
    setPreviewLimit(200);
    setPreviewLoading(true);
    setPreviewLoadingDocId(doc.doc_id);
    try {
      const result = await fetchChunks(namespace, doc.doc_id, controller.signal);
      if (reqId !== previewReqRef.current) return;
      setPreview({ doc, chunks: result.chunks });
      previewAbortRef.current = null;
    } catch (error) {
      if (reqId !== previewReqRef.current) return;
      if (error instanceof DOMException && error.name === "AbortError") return;
      onNotify(error instanceof Error ? error.message : "读取知识片段失败", "error");
    } finally {
      if (reqId === previewReqRef.current) {
        setPreviewLoading(false);
        setPreviewLoadingDocId(null);
      }
    }
  };

  const deleteDoc = async (doc: KnowledgeDocument) => {
    if (pendingDelete !== doc.doc_id) {
      setPendingDelete(doc.doc_id);
      // The "click again to confirm" state must expire on its own: otherwise a
      // single stray click minutes later deletes a document without warning.
      if (pendingDeleteTimerRef.current) clearTimeout(pendingDeleteTimerRef.current);
      pendingDeleteTimerRef.current = setTimeout(() => {
        pendingDeleteTimerRef.current = null;
        setPendingDelete((current) => (current === doc.doc_id ? null : current));
      }, 5000);
      return;
    }
    if (pendingDeleteTimerRef.current) {
      clearTimeout(pendingDeleteTimerRef.current);
      pendingDeleteTimerRef.current = null;
    }
    setDeletingId(doc.doc_id);
    try {
      const result = await removeDocument(namespace, doc.doc_id);
      onNotify(`已移除 ${result.removed} 个知识片段`, "success");
      setPendingDelete(null);
      if (preview?.doc.doc_id === doc.doc_id) closePreview();
      await Promise.all([loadDocuments(namespace), refreshMeta()]);
    } catch (error) {
      onNotify(error instanceof Error ? error.message : "删除文档失败", "error");
    } finally {
      setDeletingId(null);
    }
  };

  const runWebIngest = async () => {
    const query = webQuery.trim();
    if (!query) {
      onNotify("先写下想让她记住的网上话题", "info");
      return;
    }
    setWebBusy(true);
    setWebResult(null);
    try {
      const result = await webIngest(query, webMax);
      setWebResult(result);
      onNotify(
        result.stored > 0
          ? `已从互联网收下 ${result.stored} 个片段`
          : "没有找到可收录的内容，换个说法试试",
        result.stored > 0 ? "success" : "info",
      );
      await refreshMeta();
    } catch (error) {
      onNotify(error instanceof Error ? error.message : "联网采集失败", "error");
    } finally {
      setWebBusy(false);
    }
  };

  const runSearch = async () => {
    const query = searchQuery.trim();
    if (!query) {
      onNotify("输入一个想从记忆里打捞的话题", "info");
      return;
    }
    setSearchBusy(true);
    try {
      const result = await searchKnowledge(query, searchNs, 5);
      setSearchHits(result.results);
    } catch (error) {
      onNotify(error instanceof Error ? error.message : "检索知识库失败", "error");
    } finally {
      setSearchBusy(false);
    }
  };

  // Unmount cleanup: cancel any in-flight preview and the auto-expiry timer.
  useEffect(
    () => () => {
      previewReqRef.current += 1;
      previewAbortRef.current?.abort();
      previewAbortRef.current = null;
      if (pendingDeleteTimerRef.current) clearTimeout(pendingDeleteTimerRef.current);
    },
    [],
  );

  return (
    <DrawerShell
      eyebrow="MEMORY LIBRARY · 记忆与书库"
      title="她记得的事"
      subtitle="让角色拥有来处，也让每一句回答有迹可循。"
      icon={<BookOpenText size={22} />}
      size="xl"
      onClose={onClose}
      headerExtra={
        <div className="knowledge-total">
          <small>知识片段</small>
          <b>{totalEntries.toLocaleString("zh-CN")}</b>
        </div>
      }
    >
      <div className="knowledge-topline">
        <div
          className="tab-bar"
          role="tablist"
          aria-label="书库功能"
          onKeyDown={(event) => {
            // WAI-ARIA tabs: ←/→ moves between tabs and activates them.
            if (event.key !== "ArrowLeft" && event.key !== "ArrowRight") return;
            event.preventDefault();
            const index = TAB_ITEMS.findIndex((item) => item.id === tab);
            const delta = event.key === "ArrowRight" ? 1 : -1;
            const next = TAB_ITEMS[(index + delta + TAB_ITEMS.length) % TAB_ITEMS.length];
            if (!next) return;
            setTab(next.id);
            const buttons = event.currentTarget.querySelectorAll<HTMLButtonElement>('[role="tab"]');
            buttons[TAB_ITEMS.indexOf(next)]?.focus();
          }}
        >
          {TAB_ITEMS.map(({ id, label, icon: Icon }) => (
            <button
              key={id}
              id={`knowledge-tab-${id}`}
              type="button"
              role="tab"
              aria-selected={tab === id}
              aria-controls={`knowledge-panel-${id}`}
              tabIndex={tab === id ? 0 : -1}
              className={tab === id ? "is-active" : ""}
              onClick={() => setTab(id)}
            >
              <Icon size={15} />
              {label}
            </button>
          ))}
        </div>
        <span className="knowledge-topline-note">
          <Sparkles size={13} /> 与 {primaryName(characterName)} 共享同一个知识世界
        </span>
      </div>

      {tab === "library" && (
        <div className="knowledge-content" role="tabpanel" id="knowledge-panel-library" aria-labelledby="knowledge-tab-library">
          <section className="channel-section">
            <div className="subsection-heading">
              <div>
                <h3>启用的知识通道</h3>
                <p>每条通道从不同角度打捞相关记忆，可多选，下一次提问即生效。</p>
              </div>
              <span className="subsection-count">{enabledChannels.length} / {channels.length} 已开启</span>
            </div>
            <div className="channel-grid">
              {channels.map((channel) => {
                const on = activeChannels.includes(channel.name);
                const busy = savingChannel === channel.name;
                return (
                  <button
                    key={channel.name}
                    type="button"
                    className={`channel-card ${on ? "is-on" : ""} ${!channel.available ? "is-offline" : ""}`}
                    onClick={() => void toggleChannel(channel)}
                    disabled={!!savingChannel}
                    aria-pressed={on}
                    title={!channel.available ? channel.note : channel.label}
                  >
                    <span className="channel-kind">{channel.kind_label}</span>
                    <span className="channel-name">{channel.label}</span>
                    <span className="channel-foot">
                      <i className={`channel-led ${on ? "is-on" : ""}`} />
                      {busy ? "保存中…" : !channel.available ? "未就绪" : on ? "正在参与回答" : "点击启用"}
                    </span>
                    <span className="channel-switch" aria-hidden="true">
                      {busy ? <LoaderCircle size={13} className="spin" /> : on ? <Check size={13} /> : null}
                    </span>
                  </button>
                );
              })}
              {channels.length === 0 && !metaLoading && (
                <div className="inline-empty">
                  <Database size={17} /> 暂时读不到通道配置，稍后刷新页面再试
                </div>
              )}
            </div>
          </section>

          <section className="documents-section">
            <div className="subsection-heading documents-heading">
              <div>
                <h3>资料馆</h3>
                <p>导入文字，让它们成为角色可信的记忆来源。</p>
              </div>
              <label className="namespace-select">
                <span>查看书库</span>
                <select value={namespace} disabled={uploading} onChange={(event) => setNamespace(event.target.value)}>
                  {nsOptions.map((ns) => (
                    <option key={ns} value={ns}>
                      {nsLabel(ns)} · {counts[ns] ?? 0}
                    </option>
                  ))}
                </select>
              </label>
            </div>

            <div
              className={`upload-zone ${dragging ? "is-dragging" : ""} ${uploading ? "is-busy" : ""}`}
              onDragOver={(event) => {
                event.preventDefault();
                setDragging(true);
              }}
              onDragLeave={() => setDragging(false)}
              onDrop={(event) => {
                event.preventDefault();
                setDragging(false);
                void handleFiles(event.dataTransfer.files);
              }}
              onClick={() => !uploading && fileInputRef.current?.click()}
              role="button"
              tabIndex={0}
              onKeyDown={(event) => {
                if ((event.key === "Enter" || event.key === " ") && !uploading) {
                  event.preventDefault();
                  fileInputRef.current?.click();
                }
              }}
            >
              <input
                ref={fileInputRef}
                type="file"
                multiple
                className="sr-only"
                accept=".txt,.md,.markdown,.pdf,.docx,.csv,.json,.html,.htm,.pptx,.xlsx"
                onChange={(event) => event.target.files && void handleFiles(event.target.files)}
              />
              <span className="upload-icon">
                {uploading ? <LoaderCircle size={22} className="spin" /> : <UploadCloud size={22} />}
              </span>
              <div className="upload-copy">
                <b>{uploading ? "正在把文字放进书页…" : "拖进一页资料，或点击选择文件"}</b>
                <small>
                  将收入「{nsLabel(namespace)}」 · 支持 TXT / Markdown / PDF / Word / 表格等，单个不超过 64 MB
                </small>
              </div>
              <span className="btn-soft btn-sm upload-btn">{uploading ? "请稍候" : "选择文件"}</span>
            </div>

            <div className="doc-list-header">
              <span>{nsLabel(namespace)} · 共 {documents.length} 篇</span>
              <button type="button" className="text-link" onClick={() => void loadDocuments(namespace)}>
                刷新列表
              </button>
            </div>

            {docsLoading ? (
              <div className="doc-loading">
                <LoaderCircle size={19} className="spin" /> 正在整理书页…
              </div>
            ) : documents.length === 0 ? (
              <div className="doc-empty">
                <FileText size={24} />
                <p>这间书库还是空的</p>
                <small>上传第一份资料，或者切换到角色专属资料库看看。</small>
              </div>
            ) : (
              <>
                <div className="doc-list">
                  {documents.slice(0, docLimit).map((doc) => {
                    const expanded = preview?.doc.doc_id === doc.doc_id;
                    const loadingThisDoc = previewLoading && previewLoadingDocId === doc.doc_id;
                    return (
                      <div key={doc.doc_id} className={`doc-wrap ${expanded ? "is-expanded" : ""}`}>
                        <div className="doc-row">
                          <span className="doc-icon">
                            <FileText size={17} />
                          </span>
                          <div className="doc-copy">
                            <b title={doc.title}>{doc.title}</b>
                            <small>
                              {doc.chunk_count} 个片段 · {formatBytes(doc.size)} · {formatDate(doc.created_at)}
                              {doc.format ? ` · ${doc.format.toUpperCase()}` : ""}
                            </small>
                          </div>
                          <div className="doc-actions">
                            <button
                              type="button"
                              className={expanded ? "is-active" : ""}
                              onClick={() => void openPreview(doc)}
                              title="浏览知识片段"
                            >
                              <Eye size={15} />
                              <span>{expanded ? "收起" : "片段"}</span>
                            </button>
                            <button
                              type="button"
                              className={`doc-delete ${pendingDelete === doc.doc_id ? "is-confirming" : ""}`}
                              onClick={() => void deleteDoc(doc)}
                              disabled={deletingId === doc.doc_id}
                              title={pendingDelete === doc.doc_id ? "再点一次确认删除" : "删除整篇文档"}
                            >
                              {deletingId === doc.doc_id ? (
                                <LoaderCircle size={15} className="spin" />
                              ) : (
                                <Trash2 size={15} />
                              )}
                              <span>{pendingDelete === doc.doc_id ? "确认删除" : "移除"}</span>
                            </button>
                          </div>
                        </div>
                        {(expanded || loadingThisDoc) && (
                          <div className="doc-preview">
                            {loadingThisDoc ? (
                              <div className="doc-loading">
                                <LoaderCircle size={16} className="spin" /> 正在翻到这一页…
                              </div>
                            ) : (
                              <>
                                <div className="doc-preview-head">
                                  <span>知识片段预览</span>
                                  <button type="button" onClick={closePreview} aria-label="关闭预览">
                                    <X size={14} />
                                  </button>
                                </div>
                                <div className="doc-chunk-list">
                                  {preview?.chunks.slice(0, previewLimit).map((chunk, index) => (
                                    <div key={`${doc.doc_id}-${index}`} className="doc-chunk">
                                      <span>{String(index + 1).padStart(2, "0")}</span>
                                      <p>{chunk.text}</p>
                                    </div>
                                  ))}
                                </div>
                                {preview && preview.chunks.length > previewLimit && (
                                  <button
                                    type="button"
                                    className="btn-ghost doc-more"
                                    onClick={() => setPreviewLimit((n) => n + 200)}
                                  >
                                    再展开 {Math.min(200, preview.chunks.length - previewLimit)} 个片段{" "}
                                    <ChevronRight size={14} />
                                  </button>
                                )}
                              </>
                            )}
                          </div>
                        )}
                      </div>
                    );
                  })}
                </div>
                {documents.length > docLimit && (
                  <button type="button" className="btn-ghost doc-more" onClick={() => setDocLimit((n) => n + 30)}>
                    再展开 {Math.min(30, documents.length - docLimit)} 篇 <ChevronRight size={14} />
                  </button>
                )}
              </>
            )}
          </section>
        </div>
      )}

      {tab === "web" && (
        <div
          className="knowledge-content knowledge-narrow"
          role="tabpanel"
          id="knowledge-panel-web"
          aria-labelledby="knowledge-tab-web"
        >
          <section className="feature-intro">
            <span className="feature-intro-icon">
              <Globe2 size={25} />
            </span>
            <div>
              <span className="eyebrow">FROM THE OUTSIDE WORLD</span>
              <h3>把互联网上的一页，带回她的书桌</h3>
              <p>
                输入一个话题，Lunaria 会检索公开网页、提取正文并切分后收入「联网采集」书库。
                之后开启聊天输入框的「联网」，她就能在回答里用上这些新鲜事。
              </p>
            </div>
          </section>
          <div className="web-form-card">
            <label htmlFor="web-ingest-query">想让她了解什么？</label>
            <div className="web-input-row">
              <div className="field-with-icon">
                <Search size={17} />
                <input
                  id="web-ingest-query"
                  value={webQuery}
                  onChange={(event) => setWebQuery(event.target.value)}
                  onKeyDown={(event) => {
                    // Ignore Enter while an IME is composing (pinyin candidates).
                    if (event.key === "Enter" && !event.nativeEvent.isComposing && !webBusy) void runWebIngest();
                  }}
                  placeholder="例如：2026 年冬季上映的值得期待的电影"
                  maxLength={180}
                />
              </div>
              <label className="compact-select">
                <span>采集篇数</span>
                <select value={webMax} onChange={(event) => setWebMax(Number(event.target.value))}>
                  {[3, 5, 8, 10].map((value) => (
                    <option key={value} value={value}>
                      {value} 篇
                    </option>
                  ))}
                </select>
              </label>
              <button type="button" className="btn-primary" onClick={() => void runWebIngest()} disabled={webBusy}>
                {webBusy ? <LoaderCircle size={16} className="spin" /> : <Globe2 size={16} />}
                {webBusy ? "正在远行…" : "联网采集"}
              </button>
            </div>
            <p className="form-footnote">
              <Sparkles size={13} /> 采集可能需要十几秒；结果会写入 <code>web</code> 书库，不会改动角色原始设定。
            </p>
          </div>
          {webBusy && (
            <div className="web-progress">
              <span className="web-progress-line" />
              <p>正在检索公开网页、筛选来源、整理正文…</p>
            </div>
          )}
          {webResult && (
            <div className="web-result">
              <div className="web-result-head">
                <span className="result-check">
                  <Check size={16} />
                </span>
                <div>
                  <h4>这次带回了 {webResult.stored} 个知识片段</h4>
                  <p>来自 {webResult.sources.length} 个来源，已经收入「联网采集」。</p>
                </div>
                <button
                  type="button"
                  className="btn-soft btn-sm"
                  onClick={() => {
                    setNamespace("web");
                    setTab("library");
                  }}
                >
                  去看看
                </button>
              </div>
              <div className="source-list">
                {webResult.sources.map((source, index) => {
                  const rawUrl =
                    typeof source.url === "string"
                      ? source.url
                      : typeof source.href === "string"
                        ? source.href
                        : "";
                  // Only http(s) becomes a link. These URLs come from a third-party
                  // search provider; any other scheme (`javascript:` included) is
                  // shown as plain text and never put into an href.
                  const url = /^https?:\/\//i.test(rawUrl) ? rawUrl : "";
                  const title =
                    typeof source.title === "string"
                      ? source.title
                      : url
                        ? url.replace(/^https?:\/\//, "").slice(0, 60)
                        : `来源 ${index + 1}`;
                  const snippet =
                    typeof source.snippet === "string"
                      ? source.snippet
                      : typeof source.text === "string"
                        ? source.text.slice(0, 160)
                        : "";
                  return (
                    <div key={`${title}-${index}`} className="source-item">
                      <span>{String(index + 1).padStart(2, "0")}</span>
                      <div>
                        <b>{title}</b>
                        {snippet && <p>{snippet}</p>}
                      </div>
                      {url && (
                        <a href={url} target="_blank" rel="noreferrer noopener" title="打开来源页面">
                          <ExternalLink size={14} />
                        </a>
                      )}
                    </div>
                  );
                })}
              </div>
            </div>
          )}
        </div>
      )}

      {tab === "search" && (
        <div
          className="knowledge-content knowledge-narrow"
          role="tabpanel"
          id="knowledge-panel-search"
          aria-labelledby="knowledge-tab-search"
        >
          <section className="feature-intro">
            <span className="feature-intro-icon">
              <Search size={24} />
            </span>
            <div>
              <span className="eyebrow">SEARCH HER MEMORY</span>
              <h3>问一问，她记得什么</h3>
              <p>输入一个话题，直接查看混合检索会从书库里捞出的片段与相关度。答案只取自你选择的资料范围。</p>
            </div>
          </section>
          <div className="search-form-row">
            <div className="field-with-icon">
              <Search size={17} />
              <input
                value={searchQuery}
                onChange={(event) => setSearchQuery(event.target.value)}
                onKeyDown={(event) => {
                  if (event.key === "Enter" && !event.nativeEvent.isComposing && !searchBusy) void runSearch();
                }}
                placeholder="例如：无名者为什么会加入司辰小队？"
                maxLength={180}
                aria-label="检索问题"
              />
            </div>
            <label className="compact-select">
              <span>检索范围</span>
              <select value={searchNs} onChange={(event) => setSearchNs(event.target.value)}>
                <option value="">全部书库</option>
                {nsOptions.map((ns) => (
                  <option key={ns} value={ns}>
                    {nsLabel(ns)}
                  </option>
                ))}
              </select>
            </label>
            <button type="button" className="btn-primary" onClick={() => void runSearch()} disabled={searchBusy}>
              {searchBusy ? <LoaderCircle size={16} className="spin" /> : <Search size={16} />}
              {searchBusy ? "正在翻找…" : "检索"}
            </button>
          </div>
          {searchHits === null ? (
            <div className="search-placeholder">
              <span className="search-placeholder-rings" aria-hidden="true">
                <Search size={25} />
              </span>
              <p>记忆正在安静地等你发问</p>
              <small>试试问她的过去、认识的人，或者书库里写下的某一件事。</small>
              <div className="search-examples">
                {["无名者是谁？", "她与康斯坦丁的关系", "司辰小队"].map((example) => (
                  <button
                    key={example}
                    type="button"
                    onClick={() => {
                      setSearchQuery(example);
                      if (!searchQuery) setSearchQuery(example);
                    }}
                  >
                    {example}
                  </button>
                ))}
              </div>
            </div>
          ) : searchBusy ? null : searchHits.length === 0 ? (
            <div className="search-placeholder">
              <Search size={25} />
              <p>这一次，没有从记忆里找到相关片段</p>
              <small>换个关键词，或者把范围扩大到全部书库再试一次。</small>
            </div>
          ) : (
            <div className="search-results">
              <div className="search-results-head">
                <span>找到 {searchHits.length} 条相关记忆</span>
                <small>按相关度从高到低</small>
              </div>
              {searchHits.map((hit, index) => (
                <article key={index} className="hit-card">
                  <header>
                    <span className="hit-index">{String(index + 1).padStart(2, "0")}</span>
                    <span className="hit-ns">{hit.namespace ? nsLabel(hit.namespace) : "书库片段"}</span>
                    <span className="hit-score">
                      <i style={{ width: `${Math.min(100, Math.max(8, (hit.score > 1 ? hit.score / 2 : hit.score) * 100))}%` }} />
                      <em>{scoreLabel(hit.score)}</em>
                    </span>
                  </header>
                  <p>{hit.text}</p>
                </article>
              ))}
            </div>
          )}
        </div>
      )}
    </DrawerShell>
  );
}

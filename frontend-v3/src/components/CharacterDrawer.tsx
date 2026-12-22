import { useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import {
  ArrowLeft,
  Check,
  Crown,
  Edit3,
  Feather,
  Plus,
  Save,
  Sparkles,
  Trash2,
  UserRound,
  UsersRound,
} from "lucide-react";
import type { CharacterCard, CharacterForm, CharacterSummary } from "../types";
import {
  activateCharacter,
  createCharacter,
  deleteCharacter,
  fetchCharacter,
  updateCharacter,
} from "../lib/api";
import { primaryName, secondaryName } from "../lib/utils";
import { ConfirmDialog } from "./ConfirmDialog";
import { DrawerShell } from "./DrawerShell";

interface Props {
  characters: CharacterSummary[];
  activeId: string | null;
  onChanged: () => Promise<void>;
  onNotify: (message: string, tone?: "info" | "success" | "error") => void;
  onClose: () => void;
}

const EMPTY_FORM: CharacterForm = {
  name: "",
  description: "",
  personality: "",
  scenario: "",
  background: "",
  behavior_rules: "",
  tone: "",
  first_mes: "",
  system_prompt: "",
};

const FORM_KEYS = Object.keys(EMPTY_FORM) as Array<keyof CharacterForm>;

function isSameForm(a: CharacterForm, b: CharacterForm): boolean {
  return FORM_KEYS.every((key) => (a[key] ?? "") === (b[key] ?? ""));
}

/** 角色卡 → 编辑表单（字段与后端 `CharacterForm` 一一对应）。 */
function formFromCard(card: CharacterCard): CharacterForm {
  return {
    name: card.name,
    description: card.description ?? "",
    personality: card.personality ?? "",
    scenario: card.scenario ?? "",
    background: card.background ?? "",
    behavior_rules: card.behavior_rules ?? "",
    tone: card.tone ?? "",
    first_mes: card.first_mes ?? "",
    system_prompt: card.system_prompt ?? "",
  };
}

const FORM_FIELDS: Array<{
  key: keyof CharacterForm;
  label: string;
  hint: string;
  placeholder: string;
  rows?: number;
}> = [
  { key: "description", label: "人物小传", hint: "别人第一眼看到的她", placeholder: "一两句话介绍这个角色…", rows: 3 },
  { key: "personality", label: "性格底色", hint: "矛盾与柔软之处", placeholder: "她如何看待世界，又如何对待亲近的人…", rows: 4 },
  { key: "tone", label: "语气与文风", hint: "决定她如何开口", placeholder: "句式、口头禅、说话时的节奏…", rows: 3 },
  { key: "first_mes", label: "初遇开场白", hint: "新对话里的第一句话", placeholder: "她见到你时说的第一句话…", rows: 3 },
  { key: "scenario", label: "此刻场景", hint: "故事发生的时空", placeholder: "你们在哪里相遇？现在是什么时候？", rows: 3 },
  { key: "background", label: "过往与来处", hint: "她记得的来路", placeholder: "成长经历、重要的人和事…", rows: 4 },
  { key: "behavior_rules", label: "相处准则", hint: "言行的边界与习惯", placeholder: "她会坚持什么，又绝不会做什么…", rows: 4 },
  { key: "system_prompt", label: "高级指令 · 可选", hint: "留空则由系统自动拼装", placeholder: "只有熟悉提示词时才需要填写…", rows: 3 },
];

export function CharacterDrawer({ characters, activeId, onChanged, onNotify, onClose }: Props) {
  const [selectedId, setSelectedId] = useState<string | null>(activeId ?? characters[0]?.id ?? null);
  const [card, setCard] = useState<CharacterCard | null>(null);
  const [loadingCard, setLoadingCard] = useState(false);
  const [mode, setMode] = useState<"view" | "edit" | "create">("view");
  const [form, setForm] = useState<CharacterForm>({});
  const [saving, setSaving] = useState(false);
  const [busyAction, setBusyAction] = useState("");
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [listOpen, setListOpen] = useState(false);
  // 表单基线：进入编辑 / 新建那一刻的表单快照；当前表单与它不同即为「有未保存修改」。
  // 2026-12-19 之前没有任何脏数据保护：Esc、误点遮罩、点左侧列表都会直接丢掉整稿
  //（单个字段上限 2 万字）。
  const [formBaseline, setFormBaseline] = useState<CharacterForm | null>(null);
  // 确认「放弃修改」之后才执行的动作（切到别的角色 / 返回档案 / 关闭抽屉）。
  const [discardConfirm, setDiscardConfirm] = useState<{ run: () => void } | null>(null);
  // Guards against out-of-order responses when switching characters quickly,
  // and lets the "click again to confirm" state expire on its own.
  const loadSeqRef = useRef(0);
  const confirmTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  // 保存回填时用：`save()` 闭包里的 selectedId 可能已经过期。
  const selectedIdRef = useRef(selectedId);
  selectedIdRef.current = selectedId;

  const dirty = mode !== "view" && formBaseline !== null && !isSameForm(form, formBaseline);

  /** 有未保存修改时先确认；没有（或已确认放弃）才执行 action。 */
  const guardDirty = (action: () => void) => {
    if (!dirty) {
      action();
      return;
    }
    setDiscardConfirm({ run: action });
  };

  const selectedSummary = characters.find((character) => character.id === selectedId) ?? null;
  const latin = selectedSummary ? secondaryName(selectedSummary.name) : "";

  const loadCard = async (id: string) => {
    const seq = ++loadSeqRef.current;
    setLoadingCard(true);
    try {
      const result = await fetchCharacter(id);
      if (seq !== loadSeqRef.current) return;
      setCard(result.card);
      setMode("view");
      setConfirmDelete(false);
    } catch (error) {
      if (seq !== loadSeqRef.current) return;
      setCard(null);
      onNotify(error instanceof Error ? error.message : "读取角色档案失败", "error");
    } finally {
      if (seq === loadSeqRef.current) setLoadingCard(false);
    }
  };

  useEffect(() => {
    if (selectedId && mode !== "create") void loadCard(selectedId);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [selectedId]);

  useEffect(
    () => () => {
      loadSeqRef.current += 1;
      if (confirmTimerRef.current) clearTimeout(confirmTimerRef.current);
    },
    [],
  );

  const startEdit = () => {
    if (!card) return;
    const next = formFromCard(card);
    setForm(next);
    setFormBaseline(next);
    setMode("edit");
    setListOpen(false);
  };

  const startCreate = () => {
    setSelectedId(null);
    setCard(null);
    setForm({ ...EMPTY_FORM });
    setFormBaseline({ ...EMPTY_FORM });
    setMode("create");
    setListOpen(false);
    setConfirmDelete(false);
  };

  const cancelCreate = () => {
    const fallback = activeId ?? characters[0]?.id ?? null;
    if (!fallback) return;
    // id 会变时，selectedId 的 effect 会重新拉取档案。
    setSelectedId(fallback);
    setMode("view");
    // id 不变时 effect 不会重跑：只有这时才显式重载（例如上次读取失败、card 为空）。
    if (selectedId === fallback && !card) void loadCard(fallback);
  };

  const save = async () => {
    if (!form.name?.trim()) {
      onNotify("请先给这位角色起一个名字", "error");
      return;
    }
    setSaving(true);
    try {
      if (mode === "create") {
        const result = await createCharacter(form);
        onNotify("新的角色已经住进沙龙", "success");
        await onChanged();
        setSelectedId(result.id);
        setMode("view");
        await loadCard(result.id);
      } else if (selectedId) {
        const targetId = selectedId;
        await updateCharacter(targetId, form);
        onNotify("角色档案已保存", "success");
        await onChanged();
        // 只在用户仍停在这位角色时回填。否则会把 A 的档案盖到 B 的详情上、而列表高亮
        // 的是 B，随后「删除 / 请她相伴」作用的都是 B。
        if (selectedIdRef.current === targetId) await loadCard(targetId);
      }
    } catch (error) {
      onNotify(error instanceof Error ? error.message : "保存角色失败", "error");
    } finally {
      setSaving(false);
    }
  };

  const requestClose = () => guardDirty(onClose);

  const selectCharacter = (id: string) =>
    guardDirty(() => {
      setSelectedId(id);
      setMode("view");
      setListOpen(false);
    });

  const confirmDiscard = () => {
    const pending = discardConfirm;
    setDiscardConfirm(null);
    pending?.run();
  };

  const activate = async () => {
    if (!selectedId) return;
    setBusyAction("activate");
    try {
      await activateCharacter(selectedId);
      await onChanged();
      onNotify(`现在由${primaryName(selectedSummary?.name ?? "她")}陪你说话`, "success");
    } catch (error) {
      onNotify(error instanceof Error ? error.message : "切换角色失败", "error");
    } finally {
      setBusyAction("");
    }
  };

  const remove = async () => {
    if (!selectedId) return;
    if (!confirmDelete) {
      setConfirmDelete(true);
      if (confirmTimerRef.current) clearTimeout(confirmTimerRef.current);
      confirmTimerRef.current = setTimeout(() => {
        confirmTimerRef.current = null;
        setConfirmDelete(false);
      }, 5000);
      return;
    }
    if (confirmTimerRef.current) {
      clearTimeout(confirmTimerRef.current);
      confirmTimerRef.current = null;
    }
    setBusyAction("delete");
    try {
      await deleteCharacter(selectedId);
      onNotify("角色已从沙龙中移除", "success");
      setConfirmDelete(false);
      await onChanged();
      const next = characters.find((item) => item.id !== selectedId);
      setSelectedId(next?.id ?? null);
      if (!next) startCreate();
    } catch (error) {
      onNotify(error instanceof Error ? error.message : "删除角色失败", "error");
    } finally {
      setBusyAction("");
    }
  };

  const isActive = selectedId === activeId;
  const originalName = card?.name ?? "";
  const greeting = card?.first_mes?.trim();

  return (
    <DrawerShell
      eyebrow="CHARACTER ARCHIVE · 角色档案"
      title="沙龙里的住客"
      subtitle="每一份人设，都是一扇通往另一个灵魂的门。"
      icon={<UsersRound size={22} />}
      size="xl"
      onClose={onClose}
      onRequestClose={requestClose}
    >
      <button
        type="button"
        className="btn-soft character-mobile-list-toggle"
        onClick={() => setListOpen((value) => !value)}
      >
        <UsersRound size={15} /> {listOpen ? "收起角色列表" : `切换角色（${characters.length}）`}
      </button>
      <div className="character-layout">
        <aside className={`character-list ${listOpen ? "is-open" : ""}`} aria-label="角色列表">
          <button
            type="button"
            className="btn-soft character-add-btn"
            onClick={() => guardDirty(startCreate)}
            disabled={saving}
          >
            <Plus size={16} /> 邀请一位新角色
          </button>
          <div className="character-list-label">
            <span>已入住的角色</span>
            <small>{characters.length}</small>
          </div>
          {characters.map((character) => {
            const selected = character.id === selectedId && mode !== "create";
            return (
              <button
                key={character.id}
                type="button"
                className={`character-list-item ${selected ? "is-selected" : ""}`}
                // 保存期间锁定列表：否则保存回填会把 A 的档案盖到 B 的详情上（见 save）。
                disabled={saving}
                onClick={() => selectCharacter(character.id)}
              >
                <span className="character-seal">{primaryName(character.name).slice(0, 1)}</span>
                <span className="character-list-copy">
                  <b>{primaryName(character.name)}</b>
                  <small>{secondaryName(character.name) || "原创住客"}</small>
                </span>
                {character.active && (
                  <span className="character-active-dot" title="当前相伴">
                    <Crown size={12} />
                  </span>
                )}
              </button>
            );
          })}
        </aside>

        <div className="character-main">
          {mode === "create" ? (
            <div className="character-editor">
              <div className="editor-heading">
                <div>
                  <span className="eyebrow">A NEW SOUL</span>
                  <h3>写下她的名字</h3>
                  <p>从一句自我介绍开始，剩下的可以慢慢补充。</p>
                </div>
                <button
                  type="button"
                  className="btn-ghost"
                  onClick={() => guardDirty(cancelCreate)}
                  disabled={!selectedId && characters.length === 0}
                >
                  <ArrowLeft size={15} /> 返回
                </button>
              </div>
              <div className="form-field form-field-wide">
                <label htmlFor="character-name">名字 <em>*</em></label>
                <input
                  id="character-name"
                  value={form.name ?? ""}
                  onChange={(event) => setForm({ ...form, name: event.target.value })}
                  maxLength={48}
                  placeholder="她希望别人如何称呼她？"
                  autoFocus
                />
              </div>
              <CharacterFields form={form} setForm={setForm} />
              <EditorActions saving={saving} onSave={() => void save()} saveLabel="让她住进沙龙" />
            </div>
          ) : loadingCard ? (
            <div className="drawer-loading">
              <span className="l2d-orbit" />
              <p>正在翻阅她的档案…</p>
            </div>
          ) : !card ? (
            <div className="drawer-empty">
              <UserRound size={30} />
              <h3>还没有选定角色</h3>
              <p>从左侧选择一位住客，或者邀请一位新角色。</p>
            </div>
          ) : mode === "edit" ? (
            <div className="character-editor">
              <div className="editor-heading">
                <div>
                  <span className="eyebrow">INK &amp; MEMORY</span>
                  <h3>续写 {primaryName(originalName)}</h3>
                  <p>保存后，下一次对话会立刻使用新的设定。</p>
                </div>
                <button type="button" className="btn-ghost" onClick={() => guardDirty(() => setMode("view"))}>
                  <ArrowLeft size={15} /> 返回档案
                </button>
              </div>
              <div className="form-field form-field-wide">
                <label htmlFor="character-name">名字 <em>*</em></label>
                <input
                  id="character-name"
                  value={form.name ?? ""}
                  onChange={(event) => setForm({ ...form, name: event.target.value })}
                  maxLength={48}
                />
              </div>
              <CharacterFields form={form} setForm={setForm} />
              <EditorActions saving={saving} onSave={() => void save()} saveLabel="保存这份档案" />
            </div>
          ) : (
            <div className="character-profile">
              <div className="profile-cover">
                <div className="profile-cover-ornament" aria-hidden="true">
                  <span />
                  <Feather size={20} />
                  <span />
                </div>
                <div className="profile-name-block">
                  <span className="eyebrow">{isActive ? "CURRENT COMPANION · 此刻相伴" : "SALON GUEST · 沙龙住客"}</span>
                  <h3>{originalName}</h3>
                  {latin && <p>{latin}</p>}
                </div>
                <div className="profile-seal" aria-hidden="true">
                  {primaryName(originalName).slice(0, 1)}
                </div>
              </div>

              {greeting && (
                <blockquote className="profile-greeting">
                  <Sparkles size={15} />
                  <p>“{greeting}”</p>
                </blockquote>
              )}

              <div className="profile-actions-row">
                {isActive ? (
                  <span className="active-companion-pill">
                    <Check size={14} /> 正陪伴着你
                  </span>
                ) : (
                  <button
                    type="button"
                    className="btn-primary btn-sm"
                    onClick={() => void activate()}
                    disabled={busyAction === "activate"}
                  >
                    <Crown size={15} /> {busyAction === "activate" ? "正在走近…" : "请她相伴"}
                  </button>
                )}
                <button type="button" className="btn-soft btn-sm" onClick={startEdit}>
                  <Edit3 size={14} /> 编辑档案
                </button>
                <span className="profile-actions-spacer" />
                <button
                  type="button"
                  className={`btn-danger btn-sm ${confirmDelete ? "is-confirming" : ""}`}
                  onClick={() => void remove()}
                  disabled={busyAction === "delete" || characters.length <= 1}
                  title={characters.length <= 1 ? "至少需要保留一位角色" : "删除角色"}
                >
                  <Trash2 size={14} />
                  {confirmDelete ? "再点一次，确认删除" : "删除"}
                </button>
              </div>

              <div className="profile-sections">
                <ProfileSection title="人物小传" subtitle="ABOUT HER" text={card.description} />
                <ProfileSection title="性格底色" subtitle="THE INNER WEATHER" text={card.personality} />
                <ProfileSection title="语气与文风" subtitle="HER VOICE" text={card.tone} />
                <ProfileSection title="此刻场景" subtitle="WHERE WE ARE" text={card.scenario} />
                <ProfileSection title="过往与来处" subtitle="WHAT SHE REMEMBERS" text={card.background} />
                <ProfileSection title="相处准则" subtitle="HOW SHE STAYS HERSELF" text={card.behavior_rules} />
                {card.system_prompt && (
                  <ProfileSection title="自定义指令" subtitle="CUSTOM DIRECTIVE" text={card.system_prompt} />
                )}
              </div>
            </div>
          )}
        </div>
      </div>
      {/* 经 portal 渲染到 body：确认框要在抽屉的焦点陷阱与 Esc 处理之外，由它自己接管焦点。 */}
      {discardConfirm &&
        createPortal(
          <ConfirmDialog
            title="放下这份还没保存的修改？"
            message={`${
              mode === "create" ? form.name?.trim() || "这位新角色" : `「${primaryName(originalName)}」`
            }的设定还没保存。离开后，这些文字不会留下。`}
            label="放弃修改"
            tone="danger"
            onCancel={() => setDiscardConfirm(null)}
            onConfirm={confirmDiscard}
          />,
          document.body,
        )}
    </DrawerShell>
  );
}

function CharacterFields({
  form,
  setForm,
}: {
  form: CharacterForm;
  setForm: (next: CharacterForm) => void;
}) {
  return (
    <div className="character-form-grid">
      {FORM_FIELDS.map((field) => (
        <div
          key={field.key}
          className={`form-field ${["personality", "background", "behavior_rules"].includes(String(field.key)) ? "form-field-wide" : ""}`}
        >
          <label htmlFor={`character-${String(field.key)}`}>
            {field.label}
            <small>{field.hint}</small>
          </label>
          <textarea
            id={`character-${String(field.key)}`}
            rows={field.rows ?? 3}
            value={(form[field.key] as string | null | undefined) ?? ""}
            onChange={(event) => setForm({ ...form, [field.key]: event.target.value })}
            placeholder={field.placeholder}
            maxLength={20000}
          />
        </div>
      ))}
    </div>
  );
}

function EditorActions({
  saving,
  onSave,
  saveLabel,
}: {
  saving: boolean;
  onSave: () => void;
  saveLabel: string;
}) {
  return (
    <div className="editor-actions">
      <span>
        <Feather size={13} /> 保存后立即生效，不必重启服务
      </span>
      <button type="button" className="btn-primary" onClick={onSave} disabled={saving}>
        <Save size={16} /> {saving ? "正在落笔…" : saveLabel}
      </button>
    </div>
  );
}

function ProfileSection({ title, subtitle, text }: { title: string; subtitle: string; text?: string }) {
  if (!text?.trim()) return null;
  return (
    <section className="profile-section">
      <header>
        <div>
          <h4>{title}</h4>
          <small>{subtitle}</small>
        </div>
        <span className="section-flourish" aria-hidden="true" />
      </header>
      <p>{text}</p>
    </section>
  );
}

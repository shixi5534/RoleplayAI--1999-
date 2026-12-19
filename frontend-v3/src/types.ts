export type Role = "user" | "assistant";

export interface Live2DResult {
  model_id?: string | null;
  expression?: string | null;
  motion?: string | null;
  priority?: number | null;
}

export interface Message {
  id: string;
  role: Role;
  content: string;
  createdAt: number;
  emotion?: string;
  emotionScore?: number;
  followUps?: string[];
  live2d?: Live2DResult | null;
  error?: string;
  stopped?: boolean;
  pending?: boolean;
  greeting?: boolean;
}

export interface Session {
  id: string;
  title: string;
  createdAt: number;
  updatedAt: number;
  messages: Message[];
}

export interface CharacterSummary {
  id: string;
  name: string;
  description: string;
  active: boolean;
}

export interface CharacterCard {
  name: string;
  description: string;
  personality: string;
  scenario: string;
  background: string;
  behavior_rules: string;
  tone: string;
  first_mes: string;
  mes_example: string;
  post_history_instructions: string;
  system_prompt: string | null;
  voice_id?: string;
  voice_profile_id?: string;
  tts_speed?: number;
  tts_pitch?: number;
  tts_volume?: number;
  [key: string]: unknown;
}

export type CharacterForm = Partial<
  Pick<
    CharacterCard,
    | "name"
    | "description"
    | "personality"
    | "scenario"
    | "background"
    | "behavior_rules"
    | "tone"
    | "first_mes"
    | "system_prompt"
  >
>;

export interface LLMOverride {
  provider?: "mock" | "openai" | "deepseek" | "ollama";
  model?: string;
  base_url?: string;
  api_key?: string;
  timeout?: number;
}

export interface LLMConfig {
  provider: string;
  model: string;
  base_url: string;
  has_api_key: boolean;
  cloud_presets: Record<string, { label: string; base_url: string; models: string[] }>;
  ollama_default_url: string;
  default_ollama_models: string[];
  is_local: boolean;
  effective_temperature: number;
  effective_max_tokens: number;
}

export interface KnowledgeChannel {
  name: string;
  label: string;
  kind: string;
  kind_label: string;
  enabled: boolean;
  available: boolean;
  note: string;
}

export interface KnowledgeDocument {
  doc_id: string;
  title: string;
  chunk_count: number;
  size: number;
  created_at: number;
  format: string;
}

export interface SearchHit {
  text: string;
  score: number;
  namespace?: string;
  meta?: Record<string, unknown>;
}

export interface VoicePlan {
  id: string;
  label: string;
  description: string;
  engine: string;
  prefer_clip?: boolean;
  allow_clone?: boolean;
}

export interface VoiceCapabilities {
  configured_engine: string;
  fallback_edge: boolean;
  language: string;
  languages: string[];
  tts_backend_enabled: boolean;
  plan: VoicePlan | null;
  plans: VoicePlan[];
  runtime: {
    engine: string;
    plan: string;
    language: string;
    fallback_edge: boolean;
  };
  engines: Array<{
    engine: string;
    label: string;
    available: boolean;
    requires_gpu: boolean;
  }>;
  queue?: { depth: number; max_depth: number; inflight: number };
}

export interface VoicePreferences {
  autoSpeak: boolean;
  muted: boolean;
  speed: number;
  voiceId: string;
  edgeVoice: string;
}

export interface Preferences {
  temperature: number;
  ambient: boolean;
  reduceMotion: boolean;
  autoSpeak: boolean;
  muted: boolean;
  defaultWeb: boolean;
  voice: VoicePreferences;
}

export type DrawerName =
  | "characters"
  | "knowledge"
  | "model"
  | "voice"
  | "settings"
  | "looks"
  | null;

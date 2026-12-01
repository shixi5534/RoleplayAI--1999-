import type { AppState } from "../types/state";

export const selectSession = (state: AppState) => state.session;
export const selectSessionId = (state: AppState) => state.session.sessionId;
export const selectDraft = (state: AppState) => state.session.draft;
export const selectHistory = (state: AppState) => state.session.history;
export const selectCurrentReply = (state: AppState) => state.session.currentReply;
export const selectSessionStatus = (state: AppState) => state.session.status;
export const selectSessionError = (state: AppState) => state.session.error;
export const selectEmotion = (state: AppState) => state.session.emotion;
export const selectScore = (state: AppState) => state.session.score;
export const selectFollowUps = (state: AppState) => state.session.followUps;
export const selectUseWeb = (state: AppState) => state.session.useWeb;
export const selectTemperature = (state: AppState) => state.session.temperature;

export const selectCharacter = (state: AppState) => state.character;
export const selectCharacterId = (state: AppState) => state.character.characterId;
export const selectModelId = (state: AppState) => state.character.modelId;
export const selectCharacterEmotion = (state: AppState) => state.character.emotion;
export const selectExpression = (state: AppState) => state.character.expression;
export const selectMotion = (state: AppState) => state.character.motion;
export const selectSpeaking = (state: AppState) => state.character.speaking;

export const selectVoice = (state: AppState) => state.voice;
export const selectRecording = (state: AppState) => state.voice.recording;
export const selectPlaying = (state: AppState) => state.voice.playing;
export const selectAutoTts = (state: AppState) => state.voice.autoTts;
export const selectVolume = (state: AppState) => state.voice.volume;
export const selectVoiceError = (state: AppState) => state.voice.error;
export const selectVoiceSpeed = (state: AppState) => state.voice.speed;
export const selectVoiceVolume = (state: AppState) => state.voice.volume;

export const selectUi = (state: AppState) => state.ui;
export const selectActivePanel = (state: AppState) => state.ui.activePanel;
export const selectTheme = (state: AppState) => state.ui.theme;
export const selectDensity = (state: AppState) => state.ui.density;
export const selectReducedMotion = (state: AppState) => state.ui.reducedMotion;
export const selectScene = (state: AppState) => state.scene;
export const selectSceneProgress = (state: AppState) => state.scene.progress;
export const selectSceneStatus = (state: AppState) => state.scene.status;
export const selectSceneError = (state: AppState) => state.scene.error;

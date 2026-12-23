import type { PlcProject, ValidationMessage, ValidationResult, Issue, Decision, Entity, AnalysisRow } from '@plc/core';

export interface ProjectDto {
  id: string;
  projectName: string;
  machineName: string;
  description: string;
  plcManufacturer: string;
  plcModel: string;
  plcPlatform: string;
  programmingStandard: string;
  inputMethod: 'voice' | 'upload' | 'text' | string;
  originalInstruction: string | null;
  transcription: string | null;
  audioId: string | null;
  analysis: StoredAnalysis | null;
  ir: PlcProject | null;
  stCode: string | null;
  stManual: boolean;
  stHash: string | null;
  irHash: string | null;
  status: ProjectStatus;
  createdAt: string;
  updatedAt: string;
  validation: { status: ValidationResult['status']; counts: ValidationResult['counts']; messages: ValidationMessage[] } | null;
  versionCount: number;
}

export type ProjectStatus = 'draft' | 'transcribed' | 'logic_generated' | 'validated' | 'has_errors';

export interface ProjectListItem {
  id: string;
  projectName: string;
  machineName: string;
  description: string;
  plcPlatform: string;
  plcManufacturer: string;
  status: ProjectStatus;
  rungCount: number;
  tagCount: number;
  errors: number;
  warnings: number;
  createdAt: string;
  updatedAt: string;
}

export interface AnalysisSummary {
  original: string;
  normalized: string;
  sentences: string[];
  entities: Entity[];
  rows: AnalysisRow[];
  issues: Issue[];
  decisions: Decision[];
  canGenerate: boolean;
  requiresAcceptance: boolean;
}

export interface StoredAnalysis extends AnalysisSummary {
  acceptedAssumptions: string[];
  tagOverrides: Record<string, string>;
  buildIssues: Issue[];
  buildDecisions: Decision[];
  confirmedAt: string;
}

export interface VersionItem {
  versionNumber: number;
  label: string;
  createdAt: string;
  rungCount: number;
  tagCount: number;
  hasCode: boolean;
  stManual: boolean;
}

export interface AudioDto {
  id: string;
  source: 'recording' | 'upload';
  originalName: string;
  mime: string;
  sizeBytes: number;
  durationSec: number | null;
  url: string;
}

export interface TranscriptionDto {
  id: string;
  audioId: string;
  status: 'processing' | 'completed' | 'failed';
  stage: string;
  progress: number;
  text: string | null;
  words: Array<{ word: string; conf: number; start: number; end: number }>;
  lowConfidenceWords: Array<{ word: string; conf: number; start: number }>;
  confidence: number | null;
  lowConfidenceThreshold: number;
  model: string;
  error: string | null;
}

export interface SpeechStatus {
  engine: string;
  available: boolean;
  python: { available: boolean; command: string };
  vosk: { installed: boolean; version: string | null };
  model: { name: string; location: string; available: boolean; language: string | null; loadStatus: string; loadMessage?: string };
  ffmpeg: { available: boolean; ffprobe: boolean; version: string | null };
  problems: string[];
  setupInstructions: string[];
}

export interface SystemStatus {
  application: { name: string; version: string; node: string; offline: boolean };
  backend: { available: boolean };
  database: { available: boolean; engine: string };
  storage: { available: boolean };
  speech: { available: boolean; engine: string; modelAvailable: boolean; modelName: string; problems: string[] };
  externalServices: string;
}

export interface DashboardStats {
  totalProjects: number;
  ladderDiagrams: number;
  plcPrograms: number;
  transcriptions: number;
  validatedProjects: number;
  recentProjects: ProjectListItem[];
  recentActivity: Array<{ id: number; projectId: string | null; projectName: string | null; kind: string; message: string; createdAt: string }>;
}

export interface PlatformDto {
  id: string;
  name: string;
  vendor: string;
  status: 'implemented' | 'not-implemented';
  supportedInstructions: string[];
  addressing: { description: string; example: string };
  timerSemantics: string;
  counterSemantics: string;
  limitations: string[];
  exportFormat: string;
}

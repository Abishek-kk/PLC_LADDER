/**
 * Project persistence. All writes that touch several tables run in one transaction.
 *
 * Invariants:
 *  - The IR (ir_json) is the source of truth. Tags/programs/rungs rows are a denormalised
 *    copy rewritten on every IR save, for querying and reporting.
 *  - Unless the user explicitly marked the code as manually modified, st_code is always
 *    regenerated from the saved IR, so diagram and code cannot drift apart silently.
 *  - Validation results are recomputed and stored on every IR save.
 */
import crypto from 'node:crypto';
import fs from 'node:fs';
import { generateStructuredText, validateProject, type PlcProject, type ValidationResult, irHash } from '@plc/core';
import { transaction, type Db } from '../database/db';
import { HttpError } from '../utils/errorHandler';
import type { CreateProjectBody, UpdateProjectBody } from '../schemas/project.schema';
import { safeJoin } from '../utils/fileValidation';

export interface ProjectDto {
  id: string;
  projectName: string;
  machineName: string;
  description: string;
  plcManufacturer: string;
  plcModel: string;
  plcPlatform: string;
  programmingStandard: string;
  inputMethod: string;
  originalInstruction: string | null;
  transcription: string | null;
  audioId: string | null;
  analysis: unknown;
  ir: PlcProject | null;
  stCode: string | null;
  stManual: boolean;
  stHash: string | null;
  irHash: string | null;
  status: string;
  createdAt: string;
  updatedAt: string;
  validation: { status: ValidationResult['status']; counts: ValidationResult['counts']; messages: ValidationResult['messages'] } | null;
  versionCount: number;
}

interface ProjectRow {
  id: string;
  project_name: string;
  machine_name: string;
  description: string;
  plc_manufacturer: string;
  plc_model: string;
  plc_platform: string;
  programming_standard: string;
  input_method: string;
  original_instruction: string | null;
  transcription: string | null;
  audio_file_path: string | null;
  analysis_json: string | null;
  ir_json: string | null;
  st_code: string | null;
  st_manual: number;
  st_hash: string | null;
  project_status: string;
  created_at: string;
  updated_at: string;
}

const now = () => new Date().toISOString();

export const MANUAL_CODE_BANNER =
  '(* MANUALLY MODIFIED – this code was edited by hand and is NOT regenerated from the ladder diagram. Validate before use. *)';

export class ProjectService {
  constructor(
    private db: Db,
    private audioDir: string,
  ) {}

  logActivity(projectId: string | null, kind: string, message: string) {
    this.db.prepare('INSERT INTO activity (project_id, kind, message, created_at) VALUES (?, ?, ?, ?)').run(projectId, kind, message, now());
  }

  private row(id: string): ProjectRow {
    const r = this.db.prepare('SELECT * FROM projects WHERE id = ?').get(id) as ProjectRow | undefined;
    if (!r) throw new HttpError(404, 'PROJECT_NOT_FOUND', 'Project not found');
    return r;
  }

  private toDto(r: ProjectRow, withValidation = true): ProjectDto {
    const ir = r.ir_json ? (JSON.parse(r.ir_json) as PlcProject) : null;
    let validation: ProjectDto['validation'] = null;
    if (withValidation && ir) {
      const rows = this.db
        .prepare('SELECT * FROM validation_results WHERE project_id = ? ORDER BY id')
        .all(r.id) as Array<{ id: number; severity: 'error' | 'warning' | 'info'; error_code: string; message: string; related_rung: number | null; related_tag: string | null; recommendation: string | null }>;
      const counts = { error: 0, warning: 0, info: 0 };
      rows.forEach((v) => counts[v.severity]++);
      validation = {
        status: counts.error ? 'error' : counts.warning ? 'warning' : 'valid',
        counts,
        messages: rows.map((v, i) => ({
          id: `V${String(i + 1).padStart(3, '0')}`,
          code: v.error_code,
          severity: v.severity,
          description: v.message,
          rung: v.related_rung ?? undefined,
          tag: v.related_tag ?? undefined,
          recommendation: v.recommendation ?? '',
        })),
      };
    }
    const versionCount = (this.db.prepare('SELECT COUNT(*) AS n FROM project_versions WHERE project_id = ?').get(r.id) as { n: number }).n;
    return {
      id: r.id,
      projectName: r.project_name,
      machineName: r.machine_name,
      description: r.description,
      plcManufacturer: r.plc_manufacturer,
      plcModel: r.plc_model,
      plcPlatform: r.plc_platform,
      programmingStandard: r.programming_standard,
      inputMethod: r.input_method,
      originalInstruction: r.original_instruction,
      transcription: r.transcription,
      audioId: r.audio_file_path,
      analysis: r.analysis_json ? JSON.parse(r.analysis_json) : null,
      ir,
      stCode: r.st_code,
      stManual: r.st_manual === 1,
      stHash: r.st_hash,
      irHash: ir ? irHash(ir) : null,
      status: r.project_status,
      createdAt: r.created_at,
      updatedAt: r.updated_at,
      validation,
      versionCount,
    };
  }

  create(body: CreateProjectBody): ProjectDto {
    const id = crypto.randomUUID();
    const t = now();
    transaction(this.db, () => {
      this.db
        .prepare(
          `INSERT INTO projects (id, project_name, machine_name, description, plc_manufacturer, plc_model, plc_platform, programming_standard, input_method, project_status, created_at, updated_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'draft', ?, ?)`,
        )
        .run(id, body.projectName, body.machineName, body.description, body.plcManufacturer, body.plcModel, body.plcPlatform, body.programmingStandard, body.inputMethod, t, t);
      this.snapshot(id, 'Project created');
      this.logActivity(id, 'project.created', `Created project "${body.projectName}"`);
    });
    return this.get(id);
  }

  get(id: string): ProjectDto {
    return this.toDto(this.row(id));
  }

  list(q: { q?: string; status?: string; platform?: string; sort?: 'updated' | 'created' | 'name' }) {
    const where: string[] = [];
    const args: string[] = [];
    if (q.q) {
      where.push('(project_name LIKE ? ESCAPE \'\\\' OR machine_name LIKE ? ESCAPE \'\\\' OR description LIKE ? ESCAPE \'\\\')');
      const like = `%${q.q.replace(/[\\%_]/g, (m) => '\\' + m)}%`;
      args.push(like, like, like);
    }
    if (q.status) {
      where.push('project_status = ?');
      args.push(q.status);
    }
    if (q.platform) {
      where.push('plc_platform = ?');
      args.push(q.platform);
    }
    const order = q.sort === 'name' ? 'project_name COLLATE NOCASE ASC' : q.sort === 'created' ? 'created_at DESC' : 'updated_at DESC';
    const rows = this.db.prepare(`SELECT * FROM projects ${where.length ? 'WHERE ' + where.join(' AND ') : ''} ORDER BY ${order}`).all(...args) as unknown as ProjectRow[];
    return rows.map((r) => {
      const ir = r.ir_json ? (JSON.parse(r.ir_json) as PlcProject) : null;
      const counts = this.db.prepare("SELECT SUM(severity='error') AS e, SUM(severity='warning') AS w FROM validation_results WHERE project_id = ?").get(r.id) as { e: number | null; w: number | null };
      return {
        id: r.id,
        projectName: r.project_name,
        machineName: r.machine_name,
        description: r.description,
        plcPlatform: r.plc_platform,
        plcManufacturer: r.plc_manufacturer,
        status: r.project_status,
        rungCount: ir ? ir.programs.reduce((n, p) => n + p.rungs.length, 0) : 0,
        tagCount: ir ? ir.tags.length : 0,
        errors: counts.e ?? 0,
        warnings: counts.w ?? 0,
        createdAt: r.created_at,
        updatedAt: r.updated_at,
      };
    });
  }

  /** Apply a partial update. IR changes re-derive code, denormalised rows and validation. */
  update(id: string, body: UpdateProjectBody): ProjectDto {
    const current = this.row(id);
    transaction(this.db, () => {
      const set: Record<string, string | number | null> = {};
      const map: Array<[keyof UpdateProjectBody, keyof ProjectRow]> = [
        ['projectName', 'project_name'],
        ['machineName', 'machine_name'],
        ['description', 'description'],
        ['plcManufacturer', 'plc_manufacturer'],
        ['plcModel', 'plc_model'],
        ['plcPlatform', 'plc_platform'],
        ['inputMethod', 'input_method'],
        ['originalInstruction', 'original_instruction'],
        ['transcription', 'transcription'],
        ['audioId', 'audio_file_path'],
      ];
      for (const [k, col] of map) if (body[k] !== undefined) set[col] = body[k] as string | null;
      if (body.transcription && current.project_status === 'draft') set.project_status = 'transcribed';

      let ir: PlcProject | null = current.ir_json ? JSON.parse(current.ir_json) : null;
      const irChanged = body.ir !== undefined;
      if (irChanged) {
        ir = body.ir ?? null;
        if (ir) {
          // Keep IR metadata in step with project settings.
          ir = {
            ...ir,
            projectName: (body.projectName ?? current.project_name) || ir.projectName,
            machineName: (body.machineName ?? current.machine_name) || undefined,
            target: (body.plcPlatform ?? current.plc_platform) as PlcProject['target'],
          };
        }
        set.ir_json = ir ? JSON.stringify(ir) : null;
      }
      let stManual = current.st_manual === 1;
      if (body.stManual !== undefined) stManual = body.stManual;
      if (body.stManual === true && body.stCode !== undefined) {
        const code = body.stCode.startsWith(MANUAL_CODE_BANNER) ? body.stCode : `${MANUAL_CODE_BANNER}\n${body.stCode}`;
        set.st_code = code;
        set.st_manual = 1;
        this.logActivity(id, 'code.manual', 'Structured Text saved as manually modified');
      } else {
        set.st_manual = stManual ? 1 : 0;
      }
      if (ir && !stManual && (irChanged || body.stManual === false || current.st_code === null)) {
        const st = generateStructuredText(ir);
        set.st_code = st.code;
        set.st_hash = st.hash;
      }
      if (!ir) {
        set.st_code = null;
        set.st_hash = null;
      }
      set.updated_at = now();
      const keys = Object.keys(set);
      this.db.prepare(`UPDATE projects SET ${keys.map((k) => `${k} = ?`).join(', ')} WHERE id = ?`).run(...keys.map((k) => set[k]), id);

      if (irChanged || body.stManual !== undefined || body.stCode !== undefined) {
        this.writeDerived(id, ir);
        this.revalidate(id);
      }
      if (body.versionLabel) {
        this.snapshot(id, body.versionLabel);
        this.logActivity(id, 'project.saved', `Saved version: ${body.versionLabel}`);
      }
    });
    return this.get(id);
  }

  /** Rewrite tags/programs/rungs rows from the IR. Call inside a transaction. */
  private writeDerived(id: string, ir: PlcProject | null) {
    this.db.prepare('DELETE FROM tags WHERE project_id = ?').run(id);
    this.db.prepare('DELETE FROM programs WHERE project_id = ?').run(id);
    if (!ir) return;
    const insTag = this.db.prepare('INSERT INTO tags (project_id, tag_name, data_type, direction, address, description) VALUES (?, ?, ?, ?, ?, ?)');
    const seen = new Set<string>();
    for (const t of ir.tags) {
      // Duplicates are reported by the validator; the relational copy keeps the first.
      if (seen.has(t.name.toUpperCase())) continue;
      seen.add(t.name.toUpperCase());
      insTag.run(id, t.name, t.dataType, t.direction, t.address ?? null, t.description ?? null);
    }
    const insProg = this.db.prepare('INSERT INTO programs (project_id, program_name, program_data) VALUES (?, ?, ?)');
    const insRung = this.db.prepare('INSERT INTO rungs (program_id, rung_number, rung_data) VALUES (?, ?, ?)');
    for (const p of ir.programs) {
      const { rungs, ...meta } = p;
      const res = insProg.run(id, p.name, JSON.stringify(meta));
      rungs.forEach((r, i) => insRung.run(Number(res.lastInsertRowid), i + 1, JSON.stringify(r)));
    }
  }

  /** Recompute and store validation results. Call inside a transaction. */
  private revalidate(id: string): ValidationResult | null {
    const r = this.row(id);
    this.db.prepare('DELETE FROM validation_results WHERE project_id = ?').run(id);
    if (!r.ir_json) {
      this.db.prepare("UPDATE projects SET project_status = CASE WHEN transcription IS NOT NULL THEN 'transcribed' ELSE 'draft' END WHERE id = ?").run(id);
      return null;
    }
    const result = validateProject(JSON.parse(r.ir_json), { stCode: r.st_code ?? undefined, stManual: r.st_manual === 1 });
    const ins = this.db.prepare('INSERT INTO validation_results (project_id, severity, error_code, message, related_rung, related_tag, recommendation, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)');
    const t = now();
    for (const m of result.messages) ins.run(id, m.severity, m.code, m.description, m.rung ?? null, m.tag ?? null, m.recommendation, t);
    this.db.prepare('UPDATE projects SET project_status = ? WHERE id = ?').run(result.status === 'error' ? 'has_errors' : 'validated', id);
    return result;
  }

  private snapshot(id: string, label: string) {
    const r = this.row(id);
    const { validation: _v, versionCount: _c, ...dto } = this.toDto(r, false);
    const next = ((this.db.prepare('SELECT MAX(version_number) AS m FROM project_versions WHERE project_id = ?').get(id) as { m: number | null }).m ?? 0) + 1;
    this.db.prepare('INSERT INTO project_versions (project_id, version_number, label, project_snapshot, created_at) VALUES (?, ?, ?, ?, ?)').run(id, next, label, JSON.stringify(dto), now());
  }

  versions(id: string) {
    this.row(id);
    const rows = this.db.prepare('SELECT id, version_number, label, created_at, project_snapshot FROM project_versions WHERE project_id = ? ORDER BY version_number DESC').all(id) as Array<{
      id: number;
      version_number: number;
      label: string;
      created_at: string;
      project_snapshot: string;
    }>;
    return rows.map((v) => {
      const snap = JSON.parse(v.project_snapshot) as ProjectDto;
      return {
        versionNumber: v.version_number,
        label: v.label,
        createdAt: v.created_at,
        rungCount: snap.ir ? snap.ir.programs.reduce((n, p) => n + p.rungs.length, 0) : 0,
        tagCount: snap.ir ? snap.ir.tags.length : 0,
        hasCode: !!snap.stCode,
        stManual: snap.stManual,
      };
    });
  }

  getVersion(id: string, versionNumber: number): ProjectDto {
    const v = this.db.prepare('SELECT project_snapshot FROM project_versions WHERE project_id = ? AND version_number = ?').get(id, versionNumber) as { project_snapshot: string } | undefined;
    if (!v) throw new HttpError(404, 'VERSION_NOT_FOUND', 'Version not found');
    return JSON.parse(v.project_snapshot) as ProjectDto;
  }

  restoreVersion(id: string, versionNumber: number): ProjectDto {
    const snap = this.getVersion(id, versionNumber);
    this.update(id, {
      projectName: snap.projectName,
      machineName: snap.machineName,
      description: snap.description,
      plcManufacturer: snap.plcManufacturer,
      plcModel: snap.plcModel,
      plcPlatform: snap.plcPlatform as PlcProject['target'],
      originalInstruction: snap.originalInstruction,
      transcription: snap.transcription,
      ir: snap.ir,
      stManual: snap.stManual,
      ...(snap.stManual && snap.stCode ? { stCode: snap.stCode } : {}),
      versionLabel: `Restored version ${versionNumber}`,
    });
    transaction(this.db, () => {
      this.db.prepare('UPDATE projects SET analysis_json = ? WHERE id = ?').run(snap.analysis ? JSON.stringify(snap.analysis) : null, id);
    });
    this.logActivity(id, 'project.restored', `Restored version ${versionNumber}`);
    return this.get(id);
  }

  setAnalysis(id: string, analysis: unknown) {
    this.db.prepare('UPDATE projects SET analysis_json = ?, updated_at = ? WHERE id = ?').run(JSON.stringify(analysis), now(), id);
  }

  duplicate(id: string, newName?: string): ProjectDto {
    const r = this.row(id);
    const nid = crypto.randomUUID();
    const t = now();
    const name = (newName ?? `Copy of ${r.project_name}`).slice(0, 120);
    transaction(this.db, () => {
      this.db
        .prepare(
          `INSERT INTO projects (id, project_name, machine_name, description, plc_manufacturer, plc_model, plc_platform, programming_standard, input_method,
             original_instruction, transcription, audio_file_path, analysis_json, ir_json, st_code, st_manual, st_hash, project_status, created_at, updated_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, ?, ?, ?, ?, ?, ?, ?, ?)`,
        )
        .run(nid, name, r.machine_name, r.description, r.plc_manufacturer, r.plc_model, r.plc_platform, r.programming_standard, r.input_method,
          r.original_instruction, r.transcription, r.analysis_json, r.ir_json ? JSON.stringify({ ...JSON.parse(r.ir_json), projectName: name }) : null,
          r.st_code, r.st_manual, r.st_hash, r.project_status, t, t);
      const ir = r.ir_json ? (JSON.parse(r.ir_json) as PlcProject) : null;
      if (ir) {
        this.writeDerived(nid, { ...ir, projectName: name });
        if (r.st_manual !== 1) {
          const st = generateStructuredText({ ...ir, projectName: name });
          this.db.prepare('UPDATE projects SET st_code = ?, st_hash = ? WHERE id = ?').run(st.code, st.hash, nid);
        }
        this.revalidate(nid);
      }
      this.snapshot(nid, `Duplicated from "${r.project_name}"`);
      this.logActivity(nid, 'project.duplicated', `Duplicated "${r.project_name}" as "${name}"`);
    });
    return this.get(nid);
  }

  delete(id: string) {
    const r = this.row(id);
    const audio = this.db.prepare('SELECT stored_name FROM audio_files WHERE project_id = ?').all(id) as Array<{ stored_name: string }>;
    transaction(this.db, () => {
      this.db.prepare('DELETE FROM audio_files WHERE project_id = ?').run(id);
      this.db.prepare('DELETE FROM projects WHERE id = ?').run(id);
      this.logActivity(null, 'project.deleted', `Deleted project "${r.project_name}"`);
    });
    for (const a of audio) {
      try {
        fs.rmSync(safeJoin(this.audioDir, a.stored_name), { force: true });
      } catch {
        /* file already gone */
      }
    }
  }

  stats() {
    const one = (sql: string) => (this.db.prepare(sql).get() as { n: number }).n;
    return {
      totalProjects: one('SELECT COUNT(*) AS n FROM projects'),
      ladderDiagrams: one('SELECT COUNT(DISTINCT p.project_id) AS n FROM programs p JOIN rungs r ON r.program_id = p.id'),
      plcPrograms: one('SELECT COUNT(*) AS n FROM projects WHERE st_code IS NOT NULL'),
      transcriptions: one("SELECT COUNT(*) AS n FROM transcriptions WHERE status = 'completed'"),
      validatedProjects: one("SELECT COUNT(*) AS n FROM projects WHERE project_status = 'validated'"),
      recentProjects: this.list({ sort: 'updated' }).slice(0, 6),
      recentActivity: (this.db.prepare('SELECT a.id, a.project_id AS projectId, a.kind, a.message, a.created_at AS createdAt, p.project_name AS projectName FROM activity a LEFT JOIN projects p ON p.id = a.project_id ORDER BY a.id DESC LIMIT 12').all() as unknown[]),
    };
  }
}

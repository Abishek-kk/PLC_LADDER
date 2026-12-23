import { describe, it, expect, beforeAll, afterAll } from 'vitest';
import request from 'supertest';
import { testApp, START_STOP, binaryParser } from './helpers';

const t = testApp();
const app = t.app;
afterAll(() => t.cleanup());

async function newProject(name = 'Conveyor Line 1') {
  const res = await request(app).post('/api/projects').send({ projectName: name, machineName: 'Belt conveyor', description: 'Test', plcManufacturer: 'Generic', inputMethod: 'text' });
  expect(res.status).toBe(201);
  return res.body as { id: string; projectName: string };
}

async function svgText(projectId: string): Promise<string> {
  const r = await request(app).post('/api/export/svg').send({ projectId }).buffer(true).parse(binaryParser as never);
  expect(r.headers['content-type']).toContain('image/svg+xml');
  return (r.body as Buffer).toString('utf8');
}

async function generate(projectId: string, text = START_STOP) {
  const a = await request(app).post('/api/instructions/analyze').send({ text });
  expect(a.status).toBe(200);
  const accepted = a.body.issues.filter((i: { level: string }) => i.level === 'assumption').map((i: { id: string }) => i.id);
  return request(app).post('/api/instructions/confirm').send({ projectId, text, normalized: a.body.normalized, acceptedAssumptions: accepted });
}

describe('system', () => {
  it('health and status', async () => {
    const h = await request(app).get('/api/health');
    expect(h.body.status).toBe('ok');
    const s = await request(app).get('/api/system/status');
    expect(s.body.database.available).toBe(true);
    expect(s.body.storage.available).toBe(true);
    expect(s.body.backend.available).toBe(true);
    expect(s.headers['content-security-policy']).toContain("connect-src 'self'");
  });
  it('lists platforms honestly', async () => {
    const r = await request(app).get('/api/plc/platforms');
    const iec = r.body.find((p: { id: string }) => p.id === 'IEC_61131_3');
    expect(iec.status).toBe('implemented');
    expect(r.body.filter((p: { status: string }) => p.status === 'implemented')).toHaveLength(1);
  });
  it('lists the instruction registry', async () => {
    const r = await request(app).get('/api/plc/instructions');
    expect(r.body.instructions.some((i: { id: string; status: string }) => i.id === 'TON' && i.status === 'implemented')).toBe(true);
    expect(r.body.instructions.some((i: { id: string; status: string }) => i.id === 'PID' && i.status === 'planned')).toBe(true);
  });
  it('creates a database backup', async () => {
    const r = await request(app).post('/api/system/backup');
    expect(r.status).toBe(201);
    expect(r.body.sizeBytes).toBeGreaterThan(0);
  });
});

describe('projects', () => {
  it('create, save, reopen, edit, list/search, duplicate, delete', async () => {
    const p = await newProject('Bottling Line');
    const got = await request(app).get(`/api/projects/${p.id}`);
    expect(got.body.projectName).toBe('Bottling Line');
    expect(got.body.versionCount).toBe(1);

    const upd = await request(app).put(`/api/projects/${p.id}`).send({ description: 'Edited', transcription: 'raw text', versionLabel: 'Manual save' });
    expect(upd.body.description).toBe('Edited');
    expect(upd.body.status).toBe('transcribed');
    expect(upd.body.versionCount).toBe(2);

    const list = await request(app).get('/api/projects').query({ q: 'bottl' });
    expect(list.body.map((x: { id: string }) => x.id)).toContain(p.id);
    const none = await request(app).get('/api/projects').query({ q: 'zzz-no-match' });
    expect(none.body).toHaveLength(0);

    const dup = await request(app).post(`/api/projects/${p.id}/duplicate`).send({});
    expect(dup.status).toBe(201);
    expect(dup.body.projectName).toBe('Copy of Bottling Line');
    expect(dup.body.id).not.toBe(p.id);

    const del = await request(app).delete(`/api/projects/${p.id}`);
    expect(del.status).toBe(204);
    expect((await request(app).get(`/api/projects/${p.id}`)).status).toBe(404);
  });

  it('rejects invalid input', async () => {
    expect((await request(app).post('/api/projects').send({ projectName: '' })).status).toBe(400);
    expect((await request(app).get('/api/projects/not-a-uuid')).status).toBe(400);
    expect((await request(app).put('/api/projects/00000000-0000-4000-8000-000000000000').send({ description: 'x' })).status).toBe(404);
  });

  it('dashboard statistics come from the database', async () => {
    const before = (await request(app).get('/api/dashboard/stats')).body;
    const p = await newProject('Stats Project');
    await generate(p.id);
    const after = (await request(app).get('/api/dashboard/stats')).body;
    expect(after.totalProjects).toBe(before.totalProjects + 1);
    expect(after.ladderDiagrams).toBe(before.ladderDiagrams + 1);
    expect(after.plcPrograms).toBe(before.plcPrograms + 1);
    expect(after.recentActivity.length).toBeGreaterThan(0);
  });
});

describe('instruction workflow', () => {
  it('analyze → confirm generates IR, code and validation', async () => {
    const p = await newProject();
    const res = await generate(p.id);
    expect(res.status).toBe(200);
    const proj = res.body.project;
    expect(proj.status).toBe('validated');
    expect(proj.stCode).toContain('CONVEYOR_MOTOR := (START_BUTTON OR CONVEYOR_MOTOR) AND NOT STOP_BUTTON;');
    expect(proj.ir.tags.map((x: { name: string }) => x.name).sort()).toEqual(['CONVEYOR_MOTOR', 'START_BUTTON', 'STOP_BUTTON']);
    expect(proj.originalInstruction).toBe(START_STOP);
    expect(proj.analysis.buildDecisions.some((d: { rule: string }) => d.rule === 'R1')).toBe(true);
  });

  it('does not generate while errors remain', async () => {
    const p = await newProject();
    const res = await generate(p.id, 'Start the pump after five seconds.');
    expect(res.status).toBe(422);
    expect(res.body.issues[0].code).toBe('P_MISSING_CONDITION');
    expect((await request(app).get(`/api/projects/${p.id}`)).body.ir).toBeNull();
  });

  it('requires assumptions to be accepted', async () => {
    const p = await newProject();
    const text = 'Start the motor only when the safety guard is closed.';
    const a = await request(app).post('/api/instructions/analyze').send({ text });
    const res = await request(app).post('/api/instructions/confirm').send({ projectId: p.id, text, normalized: a.body.normalized, acceptedAssumptions: [] });
    expect(res.status).toBe(422);
    expect(res.body.issues.some((i: { code: string }) => i.code === 'B_ASSUMPTION_NOT_ACCEPTED')).toBe(true);
  });

  it('refuses to confirm text that changed after analysis', async () => {
    const p = await newProject();
    const a = await request(app).post('/api/instructions/analyze').send({ text: START_STOP });
    const res = await request(app).post('/api/instructions/confirm').send({ projectId: p.id, text: START_STOP + ' When the start button is pressed turn on the lamp.', normalized: a.body.normalized });
    expect(res.status).toBe(409);
  });

  it('applies tag corrections from the review table', async () => {
    const p = await newProject();
    const a = await request(app).post('/api/instructions/analyze').send({ text: START_STOP });
    const res = await request(app).post('/api/instructions/confirm').send({ projectId: p.id, text: START_STOP, normalized: a.body.normalized, tagOverrides: { CONVEYOR_MOTOR: 'M101_CONVEYOR' } });
    expect(res.body.project.stCode).toContain('M101_CONVEYOR := (START_BUTTON OR M101_CONVEYOR) AND NOT STOP_BUTTON;');
  });
});

describe('PLC logic endpoints', () => {
  let ir: unknown;
  beforeAll(async () => {
    const p = await newProject();
    ir = (await generate(p.id)).body.project.ir;
  });
  it('generate returns ST and ladder from the same IR', async () => {
    const r = await request(app).post('/api/plc/generate').send({ ir });
    expect(r.body.stCode).toContain(`IR hash : ${r.body.irHash}`);
    expect(r.body.svg).toContain('CONVEYOR_MOTOR');
    expect(r.body.validation.status).toBe('valid');
  });
  it('validate reports structured messages', async () => {
    const bad = JSON.parse(JSON.stringify(ir));
    bad.tags = bad.tags.filter((x: { name: string }) => x.name !== 'STOP_BUTTON');
    const r = await request(app).post('/api/plc/validate').send({ ir: bad });
    const m = r.body.messages.find((x: { code: string }) => x.code === 'V010_UNDEFINED_TAG');
    expect(m).toMatchObject({ severity: 'error', tag: 'STOP_BUTTON', rung: 1 });
    expect(m.recommendation).toBeTruthy();
    expect(m.id).toMatch(/^V\d{3}$/);
  });
  it('simulate runs scan cycles', async () => {
    let r = await request(app).post('/api/plc/simulate').send({ ir, inputs: { START_BUTTON: true } });
    expect(r.body.outputs.CONVEYOR_MOTOR).toBe(true);
    r = await request(app).post('/api/plc/simulate').send({ ir, state: r.body.state, inputs: { START_BUTTON: false } });
    expect(r.body.outputs.CONVEYOR_MOTOR).toBe(true);
    r = await request(app).post('/api/plc/simulate').send({ ir, state: r.body.state, inputs: { STOP_BUTTON: true } });
    expect(r.body.outputs.CONVEYOR_MOTOR).toBe(false);
    expect(r.body.notice).toMatch(/Not connected/);
  });
  it('compile: IEC implemented, vendors refused', async () => {
    const ok = await request(app).post('/api/plc/compile').send({ ir });
    expect(ok.body.files[0].filename).toMatch(/\.st$/);
    const no = await request(app).post('/api/plc/compile').send({ ir, target: 'SIEMENS' });
    expect(no.status).toBe(501);
  });
  it('rejects an invalid IR', async () => {
    const r = await request(app).post('/api/plc/generate').send({ ir: { foo: 1 } });
    expect(r.status).toBe(400);
  });
});

describe('consistency between diagram and code', () => {
  it('IR edits regenerate code; manual code is labelled and flagged; regenerate restores', async () => {
    const p = await newProject();
    const proj = (await generate(p.id)).body.project;
    // Edit the IR (as the ladder editor does): add a guard contact in series.
    const ir = JSON.parse(JSON.stringify(proj.ir));
    ir.tags.push({ name: 'GUARD_CLOSED', dataType: 'BOOL', direction: 'INPUT' });
    ir.programs[0].rungs[0].logic.items.push({ kind: 'contact', id: 'NEW1', variant: 'NO', tag: 'GUARD_CLOSED' });
    const saved = (await request(app).put(`/api/projects/${p.id}`).send({ ir })).body;
    expect(saved.stCode).toContain('AND GUARD_CLOSED;');
    expect(saved.stHash).toBe(saved.irHash);
    const svg = await svgText(p.id);
    expect(svg).toContain('GUARD_CLOSED');

    const manual = (await request(app).put(`/api/projects/${p.id}`).send({ stManual: true, stCode: saved.stCode + '\n(* my change *)' })).body;
    expect(manual.stManual).toBe(true);
    expect(manual.stCode.startsWith('(* MANUALLY MODIFIED')).toBe(true);
    expect(manual.validation.messages.some((m: { code: string }) => m.code === 'V100_CODE_MANUAL')).toBe(true);

    // Code alone cannot be overwritten without the manual flag.
    expect((await request(app).put(`/api/projects/${p.id}`).send({ stCode: 'X := 1;' })).status).toBe(400);

    const regen = (await request(app).put(`/api/projects/${p.id}`).send({ stManual: false })).body;
    expect(regen.stManual).toBe(false);
    expect(regen.stCode).not.toContain('my change');
    expect(regen.validation.messages.some((m: { code: string }) => m.code.startsWith('V100'))).toBe(false);
  });

  it('restores a previous version', async () => {
    const p = await newProject();
    const proj = (await generate(p.id)).body.project;
    const ir = JSON.parse(JSON.stringify(proj.ir));
    ir.programs[0].rungs = [];
    await request(app).put(`/api/projects/${p.id}`).send({ ir, versionLabel: 'Cleared rungs' });
    const versions = (await request(app).get(`/api/projects/${p.id}/versions`)).body;
    const withLogic = versions.find((v: { label: string }) => v.label === 'Logic generated from confirmed instruction');
    expect(withLogic.rungCount).toBe(1);
    const restored = (await request(app).post(`/api/projects/${p.id}/versions/${withLogic.versionNumber}/restore`)).body;
    expect(restored.ir.programs[0].rungs).toHaveLength(1);
    expect(restored.stCode).toContain('CONVEYOR_MOTOR :=');
  });
});

describe('exports contain real project data', () => {
  let projectId: string;
  beforeAll(async () => {
    const p = await newProject('Export Test');
    projectId = p.id;
    await generate(projectId);
  });
  it('ST', async () => {
    const r = await request(app).post('/api/export/st').send({ projectId });
    expect(r.headers['content-disposition']).toContain('Export_Test.st');
    expect(r.text).toContain('PROGRAM MAIN');
    expect(r.text).toContain('Project : Export Test');
  });
  it('SVG', async () => {
    const text = await svgText(projectId);
    expect(text.startsWith('<svg')).toBe(true);
    expect(text).toContain('Export Test – Ladder Logic');
    expect(text).toContain('Validation: Valid');
  });
  it('PNG', async () => {
    const r = await request(app).post('/api/export/png').send({ projectId }).buffer(true).parse(binaryParser as never);
    expect((r.body as Buffer).subarray(1, 4).toString()).toBe('PNG');
    expect((r.body as Buffer).length).toBeGreaterThan(5000);
  });
  it('ladder PDF and engineering report PDF', async () => {
    for (const kind of ['pdf', 'report']) {
      const r = await request(app).post(`/api/export/${kind}`).send({ projectId }).buffer(true).parse(binaryParser as never);
      expect((r.body as Buffer).subarray(0, 5).toString()).toBe('%PDF-');
      expect((r.body as Buffer).length).toBeGreaterThan(3000);
    }
  });
  it('JSON', async () => {
    const r = await request(app).post('/api/export/json').send({ projectId });
    const j = JSON.parse(r.text);
    expect(j.project.name).toBe('Export Test');
    expect(j.ir.tags.length).toBe(3);
    expect(j.validation.status).toBe('valid');
  });
  it('CSV I/O list', async () => {
    const r = await request(app).post('/api/export/csv').send({ projectId });
    expect(r.text).toContain('# Project,Export Test');
    expect(r.text).toContain('START_BUTTON,INPUT,DI,BOOL');
    expect(r.text).toContain('CONVEYOR_MOTOR,OUTPUT,DO,BOOL');
  });
  it('refuses to export a project without logic', async () => {
    const p = await newProject('Empty');
    expect((await request(app).post('/api/export/st').send({ projectId: p.id })).status).toBe(409);
  });
});

describe('file security', () => {
  it('rejects path traversal and malformed ids', async () => {
    expect((await request(app).get('/api/voice/..%2F..%2Fpackage.json/audio')).status).toBe(400);
    expect((await request(app).get('/api/voice/transcription/../../x')).status).toBeGreaterThanOrEqual(400);
    expect((await request(app).delete('/api/voice/abc')).status).toBe(400);
  });
});

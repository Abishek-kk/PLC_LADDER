import { useMemo, useState } from 'react';
import { Link } from 'react-router-dom';
import { Copy, Download, RefreshCw, PencilLine, Save, X, CheckCircle2, AlertTriangle } from 'lucide-react';
import { generateStructuredText, irHash, stHashFromCode } from '@plc/core';
import { api, errorMessage } from '../api/client';
import { useProject } from '../store/projectStore';
import { RequireProject } from '../components/RequireProject';
import { StCode } from '../components/StCode';
import { Alert, Badge, Button, Card, Modal, PageHeader, toast } from '../components/ui';

export default function CodeEditor() {
  return (
    <RequireProject title="The PLC code editor" needIr>
      <Inner />
    </RequireProject>
  );
}

function Inner() {
  const { project, ir, dirty, save, setProject } = useProject();
  const p = project!;
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState('');
  const [confirmEdit, setConfirmEdit] = useState(false);
  const [confirmRegen, setConfirmRegen] = useState(false);
  const [busy, setBusy] = useState(false);

  // Generated code always comes from the current logic model with the same generator the server uses.
  const generated = useMemo(() => generateStructuredText(ir!), [ir]);
  const code = p.stManual && p.stCode ? p.stCode : generated.code;
  const currentHash = irHash(ir!);
  const codeHash = stHashFromCode(code);
  const consistent = !p.stManual && codeHash === currentHash;

  async function copy() {
    try {
      await navigator.clipboard.writeText(code);
      toast.ok('Code copied to the clipboard');
    } catch {
      toast.err('The browser blocked clipboard access. Select the code and copy it manually.');
    }
  }

  async function download() {
    try {
      if (dirty) await save();
      const name = await api.download('st', { projectId: p.id });
      toast.ok(`Downloaded ${name}`);
    } catch (e) {
      toast.err(errorMessage(e));
    }
  }

  async function saveManual() {
    setBusy(true);
    try {
      if (dirty) await save();
      const updated = await api.projects.update(p.id, { stCode: draft, stManual: true, versionLabel: 'Structured Text edited manually' });
      setProject(updated);
      setEditing(false);
      toast.warn('Manual code saved. It is labelled as manually modified and is no longer regenerated from the diagram.');
    } catch (e) {
      toast.err(errorMessage(e));
    } finally {
      setBusy(false);
    }
  }

  async function regenerate() {
    setBusy(true);
    try {
      if (dirty) await save();
      const updated = await api.projects.update(p.id, { stManual: false, versionLabel: p.stManual ? 'Code regenerated from the logic model (manual edits discarded)' : undefined });
      setProject(updated);
      setConfirmRegen(false);
      toast.ok('Code regenerated from the validated logic model');
    } catch (e) {
      toast.err(errorMessage(e));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="mx-auto max-w-6xl">
      <PageHeader
        title="PLC Code Editor"
        description="IEC 61131-3 Structured Text generated deterministically from the same logic model (IR) as the ladder diagram. Edit the logic in the Ladder Editor to change the code."
        actions={
          <>
            <Button onClick={copy} icon={<Copy className="h-4 w-4" />}>Copy</Button>
            <Button onClick={download} icon={<Download className="h-4 w-4" />} data-testid="download-st">Download .st</Button>
            <Button onClick={() => (p.stManual ? setConfirmRegen(true) : void regenerate())} loading={busy && !editing} icon={<RefreshCw className="h-4 w-4" />}>Regenerate</Button>
            {!editing && <Button onClick={() => setConfirmEdit(true)} icon={<PencilLine className="h-4 w-4" />}>Edit manually</Button>}
          </>
        }
      />

      <div className="mb-4 flex flex-wrap items-center gap-3 rounded-md border border-line bg-panel px-3 py-2 text-sm" data-testid="consistency">
        {consistent ? (
          <><CheckCircle2 className="h-4 w-4 text-ok" /> <span>Code and ladder diagram are consistent: both come from logic model <code className="text-xs">{currentHash}</code>.</span></>
        ) : p.stManual ? (
          <><AlertTriangle className="h-4 w-4 text-warn" /> <span>Manually modified code. The diagram does not drive this code and consistency cannot be verified. Regenerate to restore consistency.</span></>
        ) : (
          <><AlertTriangle className="h-4 w-4 text-warn" /> <span>The code header hash does not match the logic model. Regenerate the code.</span></>
        )}
        <span className="ml-auto flex items-center gap-2">
          <Badge>Target: {ir!.target === 'IEC_61131_3' ? 'Generic IEC 61131-3' : ir!.target}</Badge>
          {dirty && <Badge tone="warn">Unsaved logic edits (preview)</Badge>}
        </span>
      </div>

      {p.stManual && !editing && (
        <Alert tone="warn" className="mb-4" title="Manually modified">
          This code was edited by hand. The logic validator reports it (V100), and exports include a “manually modified” banner. The code is never executed by this application.
        </Alert>
      )}

      {editing ? (
        <Card title="Manual edit" actions={<><Button size="sm" onClick={() => setEditing(false)} icon={<X className="h-3.5 w-3.5" />}>Cancel</Button><Button size="sm" variant="primary" loading={busy} onClick={saveManual} icon={<Save className="h-3.5 w-3.5" />}>Save manual code</Button></>}>
          <textarea className="input min-h-[60vh] font-mono text-[12.5px] leading-5" spellCheck={false} value={draft} onChange={(e) => setDraft(e.target.value)} aria-label="Structured Text" />
        </Card>
      ) : (
        <StCode code={code} />
      )}

      <Modal open={confirmEdit} title="Edit the code manually?" onClose={() => setConfirmEdit(false)} footer={<><Button onClick={() => setConfirmEdit(false)}>Cancel</Button><Button variant="primary" onClick={() => { setDraft(code); setEditing(true); setConfirmEdit(false); }}>Edit manually</Button></>}>
        <p className="text-sm">Manual changes are not converted back into the ladder diagram. After saving:</p>
        <ul className="mt-2 list-disc pl-5 text-sm text-muted">
          <li>the code is labelled “manually modified” on screen and in every export;</li>
          <li>diagram edits no longer update the code until you regenerate it;</li>
          <li>regenerating discards the manual edits (they stay in version history).</li>
        </ul>
      </Modal>
      <Modal open={confirmRegen} title="Discard manual edits?" onClose={() => setConfirmRegen(false)} footer={<><Button onClick={() => setConfirmRegen(false)}>Cancel</Button><Button variant="danger" loading={busy} onClick={regenerate}>Regenerate from logic</Button></>}>
        <p className="text-sm">The manually modified code will be replaced by code generated from the current logic model. The previous version remains available in My Projects → History.</p>
      </Modal>
      <p className="mt-4 text-xs text-muted">Generated code targets generic IEC 61131-3 and has not been verified on a specific vendor toolchain. Review and test it in your PLC engineering software before use. See <Link to="/docs" className="text-primary hover:underline">Documentation</Link> for supported instructions.</p>
    </div>
  );
}

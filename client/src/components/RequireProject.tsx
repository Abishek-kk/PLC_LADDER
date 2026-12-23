import type { ReactNode } from 'react';
import { Link } from 'react-router-dom';
import { FolderOpen, FilePlus2 } from 'lucide-react';
import { useProject } from '../store/projectStore';
import { Button, Empty, Spinner, Alert } from './ui';

/** Renders children only when a project is open (and, optionally, has generated logic). */
export function RequireProject({ children, needIr, title }: { children: ReactNode; needIr?: boolean; title: string }) {
  const { project, loading, loadError, ir } = useProject();
  if (loading) return <Spinner label="Opening project…" />;
  if (!project)
    return (
      <div className="space-y-3">
        {loadError && <Alert tone="err" title="The project could not be opened">{loadError}</Alert>}
        <Empty icon={<FolderOpen className="h-6 w-6" />} title={`${title} needs an open project`} action={
          <div className="flex gap-2">
            <Link to="/new"><Button variant="primary" icon={<FilePlus2 className="h-4 w-4" />}>New project</Button></Link>
            <Link to="/projects"><Button icon={<FolderOpen className="h-4 w-4" />}>Open project</Button></Link>
          </div>
        }>
          Create a new project or open an existing one from My Projects.
        </Empty>
      </div>
    );
  if (needIr && !ir)
    return (
      <Empty title="No PLC logic has been generated for this project yet" action={
        <div className="flex gap-2">
          <Link to="/voice"><Button>Voice input</Button></Link>
          <Link to="/analysis"><Button variant="primary">Instruction analysis</Button></Link>
        </div>
      }>
        Logic is generated only after you review and confirm an instruction. You can also start from an empty program in the Ladder Editor.
      </Empty>
    );
  return <>{children}</>;
}

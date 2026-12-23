import { Route, Routes, Link } from 'react-router-dom';
import { Layout } from './components/Layout';
import { Empty, Button } from './components/ui';
import Dashboard from './pages/Dashboard';
import NewProject from './pages/NewProject';
import VoiceInput from './pages/VoiceInput';
import InstructionAnalysis from './pages/InstructionAnalysis';
import LogicBuilder from './pages/LogicBuilder';
import LadderEditor from './pages/LadderEditor';
import CodeEditor from './pages/CodeEditor';
import Validator from './pages/Validator';
import IoConfig from './pages/IoConfig';
import Projects from './pages/Projects';
import Documentation from './pages/Documentation';
import Settings from './pages/Settings';

export default function App() {
  return (
    <Routes>
      <Route element={<Layout />}>
        <Route index element={<Dashboard />} />
        <Route path="new" element={<NewProject />} />
        <Route path="voice" element={<VoiceInput />} />
        <Route path="analysis" element={<InstructionAnalysis />} />
        <Route path="logic" element={<LogicBuilder />} />
        <Route path="ladder" element={<LadderEditor />} />
        <Route path="code" element={<CodeEditor />} />
        <Route path="validator" element={<Validator />} />
        <Route path="io" element={<IoConfig />} />
        <Route path="projects" element={<Projects />} />
        <Route path="docs" element={<Documentation />} />
        <Route path="settings" element={<Settings />} />
        <Route path="*" element={<Empty title="Page not found" action={<Link to="/"><Button>Go to dashboard</Button></Link>} />} />
      </Route>
    </Routes>
  );
}

// Renders the app's own LadderDiagram component without a browser.
// stdin: a JSON list of the component's properties; stdout: a JSON list of its HTML.
import { readFileSync } from 'node:fs';
import { createRequire } from 'node:module';
import { fileURLToPath } from 'node:url';

const client = fileURLToPath(new URL('../../client/', import.meta.url));
const require = createRequire(client + 'package.json');
const { outputFiles } = await require('esbuild').build({
  stdin: {
    contents: `export { default } from './src/components/LadderDiagram';
      export { renderToStaticMarkup } from 'react-dom/server';
      export { createElement } from 'react';`,
    resolveDir: client,
    loader: 'ts',
  },
  bundle: true, write: false, platform: 'node', format: 'cjs', jsx: 'automatic', logLevel: 'error',
});
const module = { exports: {} };
new Function('module', 'exports', 'require', outputFiles[0].text)(module, module.exports, require);
const { default: LadderDiagram, renderToStaticMarkup, createElement } = module.exports;
const programs = JSON.parse(readFileSync(0, 'utf8'));
process.stdout.write(JSON.stringify(programs.map((props) => renderToStaticMarkup(createElement(LadderDiagram, props)))));

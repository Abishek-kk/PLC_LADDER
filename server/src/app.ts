import express from 'express';
import fs from 'node:fs';
import path from 'node:path';
import { loadConfig, ROOT, type AppConfig } from './config';
import { createServices, type Services } from './services/container';
import { errorHandler, notFound } from './utils/errorHandler';
import { systemRoutes } from './routes/system.routes';
import { projectRoutes } from './routes/project.routes';
import { voiceRoutes } from './routes/voice.routes';
import { instructionRoutes } from './routes/instruction.routes';
import { plcRoutes } from './routes/plcCode.routes';
import { ladderRoutes } from './routes/ladder.routes';
import { exportRoutes } from './routes/export.routes';

export function createApp(overrides: Partial<AppConfig> = {}): { app: express.Express; services: Services } {
  const config = loadConfig(overrides);
  const services = createServices(config);
  const app = express();
  app.disable('x-powered-by');
  app.set('etag', false);

  app.use((_req, res, next) => {
    res.setHeader('X-Content-Type-Options', 'nosniff');
    res.setHeader('X-Frame-Options', 'DENY');
    res.setHeader('Referrer-Policy', 'no-referrer');
    // The application never contacts external hosts; the policy enforces that in the browser.
    res.setHeader(
      'Content-Security-Policy',
      "default-src 'self'; img-src 'self' data: blob:; media-src 'self' blob:; style-src 'self' 'unsafe-inline'; font-src 'self'; connect-src 'self'; object-src 'none'; frame-ancestors 'none'; base-uri 'self'",
    );
    next();
  });
  app.use(express.json({ limit: '4mb' }));

  app.use('/api', systemRoutes(services));
  app.use('/api/projects', projectRoutes(services));
  app.use('/api/voice', voiceRoutes(services));
  app.use('/api/instructions', instructionRoutes(services));
  app.use('/api/plc', plcRoutes());
  app.use('/api/ladder', ladderRoutes());
  app.use('/api/export', exportRoutes(services));
  app.use('/api', notFound);

  // Production: serve the built frontend from the same local server.
  const dist = path.join(ROOT, 'client', 'dist');
  if (fs.existsSync(path.join(dist, 'index.html'))) {
    app.use(express.static(dist, { index: false, maxAge: '1h' }));
    app.get('*', (_req, res) => res.sendFile(path.join(dist, 'index.html')));
  }
  app.use(errorHandler);
  return { app, services };
}

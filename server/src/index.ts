import { createApp } from './app';
import { APP_VERSION } from './config';

const { app, services } = createApp();
const host = process.env.HOST ?? '127.0.0.1';
const port = services.config.port;

const server = app.listen(port, host, async () => {
  console.log(`PLC VoiceLogic backend ${APP_VERSION} listening on http://${host === '0.0.0.0' ? 'localhost' : host}:${port}`);
  const speech = await services.speech.status(true);
  if (speech.available) console.log(`Speech engine: Vosk ${speech.vosk.version}, model ${speech.model.name} (${speech.model.language ?? 'unknown language'})`);
  else console.warn(`Speech engine unavailable: ${speech.problems.join(' ')}`);
});

function shutdown() {
  server.close(() => {
    services.db.close();
    process.exit(0);
  });
  setTimeout(() => process.exit(0), 3000).unref();
}
process.on('SIGINT', shutdown);
process.on('SIGTERM', shutdown);

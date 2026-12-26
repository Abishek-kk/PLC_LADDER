import { Globe } from 'lucide-react';

interface Props {
  onAgree: () => void;
  onDecline: () => void;
}

/** Asked once, before any text leaves this computer. */
export default function AiConsent({ onAgree, onDecline }: Props) {
  return (
    <div className="card p-6" role="alertdialog" aria-labelledby="ai-consent-title">
      <div className="flex gap-4">
        <Globe className="mt-0.5 h-5 w-5 shrink-0 text-primary" />
        <div>
          <h2 id="ai-consent-title" className="text-sm font-semibold text-ink">Your text will be sent to Groq. OK?</h2>
          <p className="mt-1 text-sm text-muted">
            The engine did not build everything from your text, or you want to improve it. Groq is an AI service on the internet. It turns your
            text into short, clear sentences for the engine. Only the text is sent, never your voice. You check the sentences before a ladder is
            drawn.
          </p>
          <div className="mt-4 flex flex-wrap gap-3">
            <button onClick={onAgree} className="btn-primary">OK, send my text</button>
            <button onClick={onDecline} className="btn-secondary">No, use only the engine</button>
          </div>
        </div>
      </div>
    </div>
  );
}

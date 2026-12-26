import { Zap } from 'lucide-react';

interface Props {
  text: string;
  onChange: (text: string) => void;
  onGenerateLadder: (text: string) => void;
  isBusy: boolean;
}

/** For a user who types instead of speaking. */
export default function TypedText({ text, onChange, onGenerateLadder, isBusy }: Props) {
  return (
    <div className="card p-5">
      <label htmlFor="typed-text" className="text-sm font-semibold text-ink">Describe your machine in your own words</label>
      <textarea
        id="typed-text"
        value={text}
        onChange={(e) => onChange(e.target.value)}
        placeholder="For example: the belt starts with the start button and stops with the stop button. After 10 boxes at sensor 1 it stops too."
        className="mt-3 w-full min-h-[160px] resize-y rounded-lg border border-border bg-bg p-4 text-sm text-ink leading-relaxed focus:border-primary focus:outline-none focus:ring-2 focus:ring-primary/20 font-sans"
        spellCheck
      />
      <div className="mt-4 flex justify-center">
        <button onClick={() => onGenerateLadder(text)} disabled={!text.trim() || isBusy} className="btn-primary">
          <Zap className="h-4 w-4" />
          Generate Ladder Logic
        </button>
      </div>
    </div>
  );
}

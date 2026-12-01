import { useState } from "react";

/**
 * Renders the first `step` items of a long history list, with a button that
 * reveals `step` more each click.
 *   <ShowMore items={list} step={20} render={(item) => <Card .../>} />
 */
export default function ShowMore({ items, step = 20, render }) {
  const [count, setCount] = useState(step);
  const shown = items.slice(0, count);
  const remaining = items.length - shown.length;
  return (
    <>
      {shown.map(render)}
      {remaining > 0 && (
        <button type="button" className="show-more-btn" onClick={() => setCount((c) => c + step)}>
          Show {Math.min(step, remaining)} more · {remaining} older
        </button>
      )}
    </>
  );
}

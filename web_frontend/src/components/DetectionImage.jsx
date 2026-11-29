import { useEffect, useState } from "react";
import { imageSrc } from "../api.js";

const LOCATION_LABEL = { cloud: "☁ Cloud", local: "💾 PC" };

/**
 * Shows a detection's annotated / original image.
 * URLs come from the backend: a cloud storage URL once uploaded,
 * otherwise the PC copy served by FastAPI.
 */
export default function DetectionImage({ detection, tall = false, onOpen }) {
  const images = {
    annotated: detection.annotated_image_available
      ? { url: imageSrc(detection.annotated_image_url), location: detection.annotated_image_location }
      : null,
    original: detection.original_image_available
      ? { url: imageSrc(detection.original_image_url), location: detection.original_image_location }
      : null,
  };
  const [failed, setFailed] = useState({}); // kind -> true if the browser couldn't load it
  const [kind, setKind] = useState(images.annotated ? "annotated" : "original");

  useEffect(() => {
    setFailed({});
    setKind(images.annotated ? "annotated" : "original");
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [detection.event_id, detection.time]);

  const kinds = ["annotated", "original"].filter((k) => images[k]?.url && !failed[k]);
  const current = kinds.includes(kind) ? kind : kinds[0];
  const image = current ? images[current] : null;

  return (
    <div className={`single-thumb${tall ? " single-thumb--tall" : ""}`}>
      {image ? (
        <button type="button" className="thumb-btn" onClick={() => onOpen?.(image.url)} aria-label="Open full image">
          <img
            key={image.url}
            className="thumb-canvas"
            src={image.url}
            alt={`${current} capture`}
            loading="lazy"
            onError={() => setFailed((f) => ({ ...f, [current]: true }))}
          />
        </button>
      ) : (
        <p className="thumb-empty">Image could not be loaded</p>
      )}

      {image && LOCATION_LABEL[image.location] && (
        <span className={`loc-chip loc-chip--${image.location}`} title={`Served from ${image.location === "cloud" ? "cloud storage" : "this PC (cloud upload pending)"}`}>
          {LOCATION_LABEL[image.location]}
        </span>
      )}

      {kinds.length === 2 && (
        <div className="seg" role="group" aria-label="Image type">
          {kinds.map((k) => (
            <button
              key={k}
              type="button"
              className={`seg-btn${current === k ? " is-active" : ""}`}
              onClick={() => setKind(k)}
            >
              {k === "annotated" ? "Detected" : "Original"}
            </button>
          ))}
        </div>
      )}
    </div>
  );
}

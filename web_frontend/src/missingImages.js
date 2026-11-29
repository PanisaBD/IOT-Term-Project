// A detection is shown only if the server has at least one of its images
// (stored on the PC and/or in cloud storage). Records with no image, or whose
// images could not be fetched from the Raspberry Pi, are hidden.

export const hasImage = (d) => !!(d.original_image_available || d.annotated_image_available);

/** Kept as a hook for the pages: returns a predicate for records to hide. */
export function useMissingImages() {
  return (d) => !hasImage(d);
}

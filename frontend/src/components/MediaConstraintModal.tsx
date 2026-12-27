import { useEffect, useRef, useState, type ChangeEvent, type FormEvent } from "react";
import { postMediaConstraints } from "../api";
import type { MediaConstraintResponse, UserProfile } from "../types";

const MAX_IMAGE_BYTES = 1_875_000;
const ALLOWED_IMAGE_TYPES = new Set([
  "image/jpeg",
  "image/png",
  "image/webp",
  "image/gif",
]);
const ALLOWED_DIETS = new Set(["veg", "jain", "egg", "nonveg"]);
const ALLOWED_ALLERGENS = new Set([
  "peanut",
  "treenut",
  "gluten",
  "dairy",
  "soy",
  "shellfish",
  "egg",
]);
const DIET_ALIASES: Record<string, string> = {
  eggetarian: "egg",
  vegetarian: "veg",
};

interface MediaConstraintModalProps {
  open: boolean;
  profile: UserProfile;
  onClose: () => void;
  onApply: (profile: UserProfile, maxEtaMinutes: number | null) => void;
}

function readImageAsBase64(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => {
      if (typeof reader.result !== "string") {
        reject(new Error("Unable to read the selected image."));
        return;
      }
      const base64 = reader.result.split(",", 2)[1];
      if (!base64) {
        reject(new Error("The selected image could not be encoded."));
        return;
      }
      resolve(base64);
    };
    reader.onerror = () => reject(new Error("Unable to read the selected image."));
    reader.readAsDataURL(file);
  });
}

export default function MediaConstraintModal({
  open,
  profile,
  onClose,
  onApply,
}: MediaConstraintModalProps) {
  const fileInputRef = useRef<HTMLInputElement>(null);
  const closeRef = useRef<HTMLButtonElement>(null);
  const returnFocusRef = useRef<HTMLElement | null>(null);
  const onCloseRef = useRef(onClose);
  const requestIdRef = useRef(0);
  onCloseRef.current = onClose;
  const [file, setFile] = useState<File | null>(null);
  const [caption, setCaption] = useState("");
  const [result, setResult] = useState<MediaConstraintResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!open) {
      requestIdRef.current += 1;
      setFile(null);
      setCaption("");
      setResult(null);
      setError(null);
      setLoading(false);
      return;
    }
    returnFocusRef.current = document.activeElement as HTMLElement | null;
    closeRef.current?.focus();
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") onCloseRef.current();
    };
    window.addEventListener("keydown", onKeyDown);
    return () => {
      window.removeEventListener("keydown", onKeyDown);
      returnFocusRef.current?.focus();
    };
  }, [open]);

  function chooseFile(event: ChangeEvent<HTMLInputElement>) {
    const selected = event.target.files?.[0] ?? null;
    setError(null);
    setResult(null);
    if (!selected) {
      setFile(null);
      return;
    }
    if (selected.size > MAX_IMAGE_BYTES) {
      setFile(null);
      event.target.value = "";
      setError("Choose an image up to 1.875 MB.");
      return;
    }
    if (!ALLOWED_IMAGE_TYPES.has(selected.type.toLowerCase())) {
      setFile(null);
      event.target.value = "";
      setError("Use a JPEG, PNG, WebP, or GIF image.");
      return;
    }
    setFile(selected);
  }

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (loading) return;
    const trimmedCaption = caption.trim();
    if (!file && !trimmedCaption) {
      setError("Add a photo or describe the dietary constraints to inspect.");
      return;
    }
    setError(null);
    setResult(null);
    setLoading(true);
    const requestId = ++requestIdRef.current;
    try {
      const imageBase64 = file ? await readImageAsBase64(file) : undefined;
      if (requestId !== requestIdRef.current) return;
      const response = await postMediaConstraints(profile, {
        caption: trimmedCaption || undefined,
        imageBase64,
        mimeType: file?.type,
      });
      if (requestId === requestIdRef.current) setResult(response);
    } catch (requestError) {
      if (requestId === requestIdRef.current) {
        setError(
          requestError instanceof Error
            ? requestError.message
            : "Unable to parse the media constraints.",
        );
      }
    } finally {
      if (requestId === requestIdRef.current) setLoading(false);
    }
  }

  function applyConfirmedConstraints() {
    if (!result?.requires_user_confirmation) return;
    const delta = result.profile_delta;
    const nextProfile: UserProfile = {
      ...profile,
      ...(delta.diet &&
      ALLOWED_DIETS.has(DIET_ALIASES[delta.diet] ?? delta.diet)
        ? { diet: DIET_ALIASES[delta.diet] ?? delta.diet }
        : {}),
      ...(delta.allergens.length > 0
        ? {
            allergens: Array.from(
              new Set([
                ...profile.allergens,
                ...delta.allergens.filter((allergen) =>
                  ALLOWED_ALLERGENS.has(allergen),
                ),
              ]),
            ),
          }
        : {}),
      ...(typeof delta.budget === "number" &&
      Number.isFinite(delta.budget) &&
      delta.budget >= 0
        ? { budget: delta.budget }
        : {}),
    };
    onApply(
      nextProfile,
      typeof result.extracted_constraints.max_eta_minutes === "number" &&
        Number.isFinite(result.extracted_constraints.max_eta_minutes) &&
        result.extracted_constraints.max_eta_minutes >= 0
        ? result.extracted_constraints.max_eta_minutes
        : null,
    );
    onClose();
  }

  if (!open) return null;

  return (
    <div className="media-modal-backdrop">
      <section
        className="media-constraint-modal panel"
        role="dialog"
        aria-modal="true"
        aria-labelledby="media-constraint-title"
      >
        <header className="media-modal-heading">
          <div>
            <p className="eyebrow mono">PROFILE / MEDIA</p>
            <h2 id="media-constraint-title">Photo-to-constraint check</h2>
          </div>
          <button
            ref={closeRef}
            className="eval-close"
            type="button"
            aria-label="Close photo constraints"
            onClick={onClose}
          >
            ×
          </button>
        </header>

        <p className="media-modal-intro">
          Add a menu photo or caption. Nothing changes in your profile until
          you review and confirm the extracted constraints.
        </p>

        <form className="media-constraint-form" onSubmit={submit}>
          <label className="media-file-picker">
            <span className="mono">OPTIONAL MENU PHOTO · MAX 1.875 MB</span>
            <input
              ref={fileInputRef}
              type="file"
              accept="image/jpeg,image/png,image/webp,image/gif"
              onChange={chooseFile}
              disabled={loading}
            />
          </label>
          {file && <p className="media-file-name">{file.name}</p>}

          <label className="media-caption-label">
            <span className="mono">CAPTION OR DIETARY NOTES</span>
            <textarea
              value={caption}
              onChange={(event) => {
                setCaption(event.target.value);
                setResult(null);
                setError(null);
              }}
              rows={3}
              maxLength={3000}
              placeholder="For example: vegetarian, no peanuts, under ₹400"
              disabled={loading}
            />
          </label>

          {error && <p className="media-modal-error" role="alert">{error}</p>}
          <button
            className="media-submit-button"
            type="submit"
            disabled={loading || (!file && !caption.trim())}
          >
            {loading ? "Inspecting…" : "Inspect constraints"}
          </button>
        </form>

        {result && (
          <div className="media-constraint-result" aria-live="polite">
            <p className="eyebrow mono">
              EXTRACTED · {result.mode.replace(/_/g, " ")}
            </p>
            <div className="media-extracted-chips">
              {result.extracted_constraints.diet && (
                <span>DIET: {result.extracted_constraints.diet}</span>
              )}
              {result.extracted_constraints.allergens.map((allergen) => (
                <span key={allergen}>AVOID: {allergen.replace("_", " ")}</span>
              ))}
              {result.extracted_constraints.budget != null && (
                <span>
                  BUDGET CAP: ₹
                  {result.extracted_constraints.budget.toLocaleString("en-IN")}
                </span>
              )}
              {result.extracted_constraints.max_eta_minutes != null && (
                <span>ETA: ≤{result.extracted_constraints.max_eta_minutes} min</span>
              )}
              {result.extracted_constraints.diet == null &&
                result.extracted_constraints.allergens.length === 0 &&
                result.extracted_constraints.budget == null &&
                result.extracted_constraints.max_eta_minutes == null && (
                  <span>No supported constraints detected.</span>
                )}
            </div>
            {result.warnings.map((warning, index) => (
              <p className="media-modal-warning" key={`${warning}-${index}`}>
                {warning}
              </p>
            ))}
            {result.requires_user_confirmation ? (
              <div className="media-confirmation">
                <p>Review the extracted values above before applying them.</p>
                <button
                  className="media-submit-button"
                  type="button"
                  onClick={applyConfirmedConstraints}
                >
                  Confirm and apply to profile
                </button>
              </div>
            ) : (
              <p className="media-modal-warning" role="alert">
                The response did not request user confirmation. These values
                cannot be applied.
              </p>
            )}
          </div>
        )}
      </section>
    </div>
  );
}

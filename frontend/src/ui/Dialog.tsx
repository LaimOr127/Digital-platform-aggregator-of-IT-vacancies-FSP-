// Модальное окно на нативном <dialog>: фокус-ловушка, Esc и доступность — из браузера.
import { useScreenCopy } from "../i18n/useScreenCopy";
import { X } from "lucide-react";
import { useId, useLayoutEffect, useRef, type ReactNode } from "react";

type Props = {
  open: boolean;
  title: string;
  onClose: () => void;
  children: ReactNode;
  wide?: boolean;
  mobileSheet?: boolean;
  initialFocus?: string;
  /** Запрет закрытия (Esc, крестик), пока идёт операция. */
  busy?: boolean;
};

export function Dialog({ open, title, onClose, children, wide, mobileSheet, initialFocus, busy }: Props) {
  const t = useScreenCopy();
  const ref = useRef<HTMLDialogElement>(null);
  const titleId = useId();
  const close = () => {
    if (!busy) onClose();
  };

  useLayoutEffect(() => {
    const dialog = ref.current;
    if (!open || !dialog) return;
    const trigger = document.activeElement;
    dialog.showModal?.();
    if (initialFocus) dialog.querySelector<HTMLElement>(initialFocus)?.focus({ preventScroll: true });
    return () => {
      if (dialog.open) dialog.close?.();
      if (trigger instanceof HTMLElement && trigger.isConnected) {
        trigger.focus({ preventScroll: true });
      }
    };
  }, [open, initialFocus]);

  return (
    <dialog
      ref={ref}
      onCancel={(e) => {
        e.preventDefault();
        close();
      }}
      aria-labelledby={titleId}
      className={`m-auto max-h-[90dvh] w-[calc(100%-2rem)] overflow-hidden ${wide ? "max-w-2xl" : "max-w-md"} rounded-3xl border border-line bg-surface p-0 text-fg backdrop:bg-black/70 backdrop:backdrop-blur-sm ${mobileSheet ? "mobile-sheet" : ""}`}
    >
      {open && (
        <div className="flex max-h-[85dvh] flex-col">
          <header className="flex shrink-0 items-center justify-between gap-3 border-b border-line py-2 pr-2 pl-5">
            <h2 id={titleId} className="font-semibold">
              {title}
            </h2>
            <button
              type="button"
              onClick={close}
              disabled={busy}
              aria-label={t("Закрыть")}
              className="grid size-11 shrink-0 place-items-center rounded-md text-muted hover:bg-surface-2 hover:text-fg disabled:opacity-40"
            >
              <X className="size-4" />
            </button>
          </header>
          <div className="min-h-0 overflow-y-auto px-5 py-5">{children}</div>
        </div>
      )}
    </dialog>
  );
}

import { useScreenCopy } from "../i18n/useScreenCopy";
import type { ReactNode } from "react";
import { Button } from "./Button";
import { Dialog } from "./Dialog";

type Props = {
  open: boolean;
  title: string;
  confirmLabel: string;
  pending: boolean;
  onConfirm: () => void;
  onClose: () => void;
  children: ReactNode;
  /** danger — необратимое удаление/отзыв; primary — согласие (например, принять оффер) */
  tone?: "danger" | "primary";
};

/** Подтверждение необратимого действия: закрыть нельзя, пока запрос выполняется. */
export function ConfirmDialog({ open, title, confirmLabel, pending, onConfirm, onClose, children, tone = "danger" }: Props) {
  const t = useScreenCopy();
  return (
    <Dialog open={open} title={title} onClose={onClose} busy={pending}>
      <div className="text-sm text-muted">{children}</div>
      <div className="mt-6 flex justify-end gap-3">
        <Button variant="ghost" onClick={onClose} disabled={pending}>
          {t("Отмена")}
        </Button>
        <Button variant={tone} onClick={onConfirm} loading={pending}>
          {confirmLabel}
        </Button>
      </div>
    </Dialog>
  );
}

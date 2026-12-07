// Вилка с пометкой: по требованию организаторов видно, что сумма — до вычета налогов.
import { useFormats } from "../i18n/useFormats";

export function Salary({ min, max }: { min?: number | null; max?: number | null }) {
  const { formatSalaryRange, salaryNote: SALARY_NOTE } = useFormats();
  return (
    <>
      {formatSalaryRange(min, max)}
      {(min || max) && <span className="ml-1.5 text-xs font-normal text-muted">{SALARY_NOTE}</span>}
    </>
  );
}

export const fspEnabled = import.meta.env.VITE_FSP_DISABLED !== "true";

const pilotEmail = import.meta.env.VITE_PILOT_EMAIL?.trim();
const pilotSubject = encodeURIComponent("Пилот IT Match: отбор на одну вакансию");
const pilotBody = encodeURIComponent("Здравствуйте! Хотим обсудить пилот.\n\nКомпания:\nВакансия:\nСколько кандидатов планируем пригласить:\n");

export const pilotContact =
  pilotEmail && /^[\w.+-]+@[\w-]+(?:\.[\w-]+)+$/.test(pilotEmail)
    ? `mailto:${pilotEmail}?subject=${pilotSubject}&body=${pilotBody}`
    : null;

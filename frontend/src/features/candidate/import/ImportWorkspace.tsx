import { useEffect, useState } from "react";
import { Outlet, useMatch } from "react-router";
import type { AppliedFields } from "../../../api/imports";
import type { Profile } from "../../../api/types";
import { ProfilePage } from "../ProfilePage";
import type { MemoryFiles } from "./batch";

export type AppliedProfile = { fields: AppliedFields; profile: Profile };
export type ImportWorkspaceContext = {
  actorId: string;
  files: Map<string, MemoryFiles>;
  onApplied: (value: AppliedProfile) => void;
};

export function ImportWorkspace({ actorId, files }: Pick<ImportWorkspaceContext, "actorId" | "files">) {
  const onProfile = Boolean(useMatch({ path: "/app", end: true }));
  const [visitedProfile, setVisitedProfile] = useState(onProfile);
  const [applied, setApplied] = useState<AppliedProfile>();

  useEffect(() => {
    if (onProfile) setVisitedProfile(true);
  }, [onProfile]);

  return (
    <>
      {(visitedProfile || onProfile) && <div hidden={!onProfile}><ProfilePage active={onProfile} applied={applied} /></div>}
      <Outlet context={{ actorId, files, onApplied: setApplied } satisfies ImportWorkspaceContext} />
    </>
  );
}

// SPDX-FileCopyrightText: Copyright © 2026 Idiap Research Institute <contact@idiap.ch>
//
// SPDX-FileContributor: Danilo Gusicuma <danilo.gusicuma@idiap.ch>
// Neuro-symbolic AI Group
//
// SPDX-License-Identifier: Apache-2.0
import { BookOpen, ChevronRight, Search } from "lucide-react";
import { Link, useSearchParams } from "react-router-dom";

import { EmptyState, LoadingState, PageError } from "@/components/feedback";
import { PageHeader } from "@/components/page-header";
import {
  Collapsible,
  CollapsibleContent,
  CollapsibleTrigger,
} from "@/components/ui/collapsible";
import { Searchbar } from "@/components/ui/searchbar";
import { skillCountLabel } from "@/lib/skills";
import { useSourceCatalog } from "@/lib/use-source-catalog";

function BranchTrigger({ label, count }) {
  return (
    <CollapsibleTrigger className="skill-branch-trigger">
      <ChevronRight className="skill-disclosure-chevron" aria-hidden="true" />
      <span>{label}</span>
      <small>{skillCountLabel(count)}</small>
    </CollapsibleTrigger>
  );
}

function SkillLeaf({ skill, level }) {
  return (
    <div className="skill-leaf-item" role="treeitem" aria-level={level}>
      <Link className="skill-leaf" to={skill.detail_url || `/skills/${encodeURIComponent(skill.skill_id)}`}>
        <span className="asset-icon"><BookOpen aria-hidden="true" /></span>
        <span className="skill-row-copy">
          <strong>{skill.display_name}</strong>
          <small>{skill.description}</small>
          <code>{skill.skill_id}</code>
        </span>
        <ChevronRight className="row-chevron" aria-hidden="true" />
      </Link>
    </div>
  );
}

function SkillBranch({ branch, reveal, level = 1 }) {
  const ungrouped = branch.id === "ungrouped";
  const childLevel = ungrouped ? level : level + 1;
  const groups = branch.themes ?? branch.clusters;
  const children = groups
    ? groups.map((group) => (
      <SkillBranch key={group.id} branch={group} reveal={reveal} level={childLevel} />
    ))
    : branch.skills.map((skill) => (
      <SkillLeaf key={skill.skill_id} skill={skill} level={childLevel} />
    ));

  if (ungrouped) return children;

  const branchClass = ["skill-role", "skill-theme", "skill-cluster"][level - 1] || "skill-cluster";
  return (
    <Collapsible className={`skill-branch ${branchClass}`} defaultOpen={reveal} role="treeitem" aria-level={level}>
      <BranchTrigger label={branch.label} count={branch.count} />
      <CollapsibleContent className="skill-branch-content" role="group">
        {children}
      </CollapsibleContent>
    </Collapsible>
  );
}

export function SkillsPage() {
  const [searchParams, setSearchParams] = useSearchParams();
  const query = searchParams.get("q") || "";
  const { value: catalog, error } = useSourceCatalog("skills", query);

  function search(event) {
    const next = new URLSearchParams(searchParams);
    const value = event.target.value;
    if (value) next.set("q", value);
    else next.delete("q");
    next.delete("page");
    setSearchParams(next, { replace: true });
  }

  if (error) return <PageError error={error} />;
  if (!catalog) return <LoadingState label="Loading skills…" />;

  const reveal = Boolean(query.trim());
  return (
    <>
      <PageHeader title="Skills" />
      <div className="skills-toolbar">
        <Searchbar className="skills-search" label="Search skills" value={query} onChange={search} placeholder="Search skills…" />
        <span>{skillCountLabel(catalog.total)}</span>
      </div>
      {catalog.groups.length ? (
        <section className="skills-tree" role="tree" aria-label="Canonical skills">
          {catalog.groups.map((group) => <Collapsible key={group.source.id} className="skill-branch skill-role" defaultOpen role="treeitem" aria-level={1}>
            <CollapsibleTrigger className="skill-branch-trigger"><ChevronRight className="skill-disclosure-chevron" aria-hidden="true" /><span>{group.source.name}</span><small>{group.source.kind === "mcp" ? "MCP connection" : "Imported package"} · {skillCountLabel(group.hierarchy.total)}</small></CollapsibleTrigger>
            <CollapsibleContent className="skill-branch-content" role="group">
              {(group.error || group.source.error) && <p role="status">{group.error || group.source.error}</p>}
              {group.hierarchy.roles.map((role) => <SkillBranch key={`${role.id}:${reveal}`} branch={role} reveal={reveal} level={2} />)}
              {!group.hierarchy.total && <p>{query ? "No matching skills in this source." : "No skills available in this source."}</p>}
            </CollapsibleContent>
          </Collapsible>)}
        </section>
      ) : <EmptyState icon={Search} title="No matching skills" description="Try a different identifier, description, role, theme, or cluster." />}
    </>
  );
}

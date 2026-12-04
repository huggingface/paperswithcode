import { Link } from "react-router-dom";
import { Icon } from "@/components/Icon";
import LatexTitle from "@/components/LatexTitle";
import type { OrganizationSummary } from "@/lib/api/catalog.types";
import { organizationShortName } from "@/lib/organizationNames";

const renderTitleOrg = (o: OrganizationSummary) => {
  const orgLabel = organizationShortName(o) ?? o.name;
  return (
    <Link
      key={o.id}
      to={`/orgs/${o.slug}`}
      className={`detail-title-org${o.logo_url ? " detail-title-org--logo" : ""}`}
      title={o.name}
      aria-label={o.name}
    >
      {o.logo_url ? (
        <img
          src={o.logo_url}
          alt=""
          onError={(e) => {
            e.currentTarget.parentElement?.classList.remove("detail-title-org--logo");
            e.currentTarget.replaceWith(orgLabel);
          }}
        />
      ) : (
        orgLabel
      )}
    </Link>
  );
};

interface PaperTitleProps {
  title: string;
  organizations: OrganizationSummary[];
  onEditOrganizations: () => void;
}

export function PaperTitle({ title, organizations, onEditOrganizations }: PaperTitleProps) {
  return (
    <h1 className="detail-title">
      <LatexTitle title={title} />
      {organizations.slice(0, -1).map(renderTitleOrg)}
      {/* Keep the pencil on the last org's line so it stays pinned to that logo. */}
      <span className="detail-title-tail">
        {organizations.slice(-1).map(renderTitleOrg)}
        <button
          type="button"
          className="detail-title-edit"
          onClick={onEditOrganizations}
          title="Edit organizations"
          aria-label="Edit organizations"
        >
          <Icon name="pencil" size={11} />
        </button>
      </span>
    </h1>
  );
}

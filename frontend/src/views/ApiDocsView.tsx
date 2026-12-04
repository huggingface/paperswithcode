import { useRef } from "react";
import { useQuery } from "@tanstack/react-query";
import { publicSpecQuery } from "@/lib/api/publicDocs";
import { useDocumentTitle } from "@/hooks/useDocumentTitle";
import { ApiChangelog } from "@/components/api-docs/ApiChangelog";
import { Endpoint } from "@/components/api-docs/ApiEndpoint";
import { ApiGuides } from "@/components/api-docs/ApiGuides";
import { ResponseModels } from "@/components/api-docs/ApiSchema";
import { ApiSidebar } from "@/components/api-docs/ApiSidebar";
import { useHashTarget, useHeaderBand } from "@/components/api-docs/useApiDocsLayout";
import "./ApiDocsView.css";

export default function ApiDocsView() {
  const docsRef = useRef<HTMLDivElement>(null);
  useHeaderBand(docsRef);
  const { data, isPending, isError, refetch } = useQuery(publicSpecQuery);
  useDocumentTitle("API documentation — Papers With Code", { restorePrevious: true });
  useHashTarget(Boolean(data));
  return (
    <div className="api-docs" ref={docsRef}>
      <ApiSidebar spec={data} />
      <div className="api-content">
        <ApiGuides spec={data} />
        <ApiChangelog />
        {isPending && <p role="status">Loading endpoint reference…</p>}
        {isError && (
          <div role="alert">
            <p>Could not load the endpoint reference.</p>
            <button onClick={() => void refetch()}>Retry</button>
          </div>
        )}
        {data && (
          <>
            {Object.entries(data.paths).map(([path, { get }]) => (
              <Endpoint key={path} path={path} operation={get} />
            ))}
            <ResponseModels spec={data} />
          </>
        )}
      </div>
    </div>
  );
}

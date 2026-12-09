import { Link, useLocation } from "react-router-dom";

const SiteFooter = () => {
  const { pathname } = useLocation();

  if (pathname === "/chat" || pathname.startsWith("/chat/") || pathname.startsWith("/pdf/")) return null;

  return (
    <footer className="site-footer">
      <div className="site-footer-inner">
        <span>© {new Date().getFullYear()} Hugging Face</span>
        <Link to="/docs/api">API</Link>
        <Link to="/mcp">MCP</Link>
        <Link to="/privacy">Privacy</Link>
        <a
          href="https://github.com/huggingface/paperswithcode-feedback/issues"
          target="_blank"
          rel="noreferrer"
        >
          Feedback
        </a>
        <a href="https://x.com/paperswithcodee" target="_blank" rel="noreferrer">
          Follow us on X
        </a>
        <a href="https://www.linkedin.com/company/paperswithcode" target="_blank" rel="noreferrer">
          Follow us on LinkedIn
        </a>
      </div>
    </footer>
  );
};

export default SiteFooter;

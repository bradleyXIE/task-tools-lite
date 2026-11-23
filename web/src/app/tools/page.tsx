import { redirect } from "next/navigation";

// The Tools page is hidden for now (not linked from the nav). Its UI lives in components/ToolsPanel.tsx;
// restore it by rendering <ToolsPanel /> here and adding the link back in app/layout.tsx.
export default function ToolsPage() {
  redirect("/tasks");
}

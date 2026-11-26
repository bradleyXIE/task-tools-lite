import type { Metadata } from "next";
import Link from "next/link";
import "./globals.css";

export const metadata: Metadata = { title: "Task Tools", description: "Tasks and tools console" };

/**
 * Fixed-height app shell: the header never scrolls away and each page fills the rest of the viewport,
 * scrolling inside its own panels instead of growing the document past one screen.
 */
export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en">
      <body className="app-shell flex h-dvh flex-col overflow-hidden antialiased">
        <header className="mx-auto w-full max-w-7xl shrink-0 px-4 lg:px-6">
          <nav className="flex h-11 items-center gap-6 border-b border-line text-sm">
            <Link href="/tasks" className="font-semibold tracking-tight">Task Tools</Link>
            <Link href="/tasks" className="text-muted hover:text-fg">Tasks</Link>
            <Link href="/tools" className="text-muted hover:text-fg">Tools</Link>
            <Link href="/settings" className="ml-auto text-muted hover:text-fg">Settings</Link>
          </nav>
        </header>
        <main className="flex min-h-0 flex-1 flex-col overflow-y-auto">{children}</main>
      </body>
    </html>
  );
}

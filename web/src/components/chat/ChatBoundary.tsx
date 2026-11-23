"use client";
import { Component, type ReactNode } from "react";
import { Button } from "../ui";

/** Keeps a rendering bug in the chat from taking the whole task page down; "Reload chat" remounts it. */
export class ChatBoundary extends Component<{ children: ReactNode }, { failed: boolean }> {
  state = { failed: false };

  static getDerivedStateFromError() {
    return { failed: true };
  }

  componentDidCatch(error: unknown) {
    console.error("Chat view crashed", error);
  }

  render() {
    if (!this.state.failed) return this.props.children;
    return (
      <section role="alert" className="chat-pane grid place-items-center rounded-lg border border-line bg-surface p-6 text-center">
        <div className="space-y-3">
          <p className="text-sm text-red-700 dark:text-red-300">The chat view hit an unexpected error.</p>
          <Button onClick={() => this.setState({ failed: false })}>Reload chat</Button>
        </div>
      </section>
    );
  }
}

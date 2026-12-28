import { useEffect, useState, type FormEvent } from "react";

import { loginAuth, setupAuth } from "../lib/api";
import type { AuthStatus } from "../types/api";

interface LoginPortalProps {
  authStatus: AuthStatus;
  notice?: string | null;
  onAuthenticated: (status: AuthStatus) => void;
}

export function LoginPortal({
  authStatus,
  notice = null,
  onAuthenticated,
}: LoginPortalProps) {
  const [displayName, setDisplayName] = useState(authStatus.display_name ?? "");
  const [email, setEmail] = useState(authStatus.email ?? "");
  const [passcode, setPasscode] = useState("");
  const [editProfileOpen, setEditProfileOpen] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    setDisplayName(authStatus.display_name ?? "");
    setEmail(authStatus.email ?? "");
    setPasscode("");
    setEditProfileOpen(false);
    setError(null);
  }, [authStatus.initialized, authStatus.display_name, authStatus.email, authStatus.passcode_enabled]);

  const handleSetupSubmit = async (event: FormEvent) => {
    event.preventDefault();
    const cleanedName = displayName.trim();
    if (!cleanedName) {
      setError("请填写你的称呼");
      return;
    }

    setSubmitting(true);
    setError(null);
    try {
      const next = await setupAuth({
        display_name: cleanedName,
        email: email.trim() || null,
        passcode: passcode.trim() || null,
      });
      onAuthenticated(next);
    } catch (err) {
      setError(err instanceof Error ? err.message : "创建本地档案失败");
    } finally {
      setSubmitting(false);
    }
  };

  const handleLoginSubmit = async (event: FormEvent) => {
    event.preventDefault();
    if (authStatus.passcode_enabled && !passcode.trim()) {
      setError("请输入访问口令");
      return;
    }

    setSubmitting(true);
    setError(null);
    try {
      const payload = authStatus.passcode_enabled
        ? { passcode: passcode.trim() }
        : editProfileOpen
          ? {
              display_name: displayName.trim() || undefined,
              email: email.trim() || null,
            }
          : {};
      const next = await loginAuth(payload);
      onAuthenticated(next);
    } catch (err) {
      setError(err instanceof Error ? err.message : "登录失败");
    } finally {
      setSubmitting(false);
    }
  };

  const canSubmitSetup = !submitting && displayName.trim().length > 0;
  const canSubmitLogin =
    !submitting && (!authStatus.passcode_enabled || passcode.trim().length > 0);

  return (
    <main className="min-h-screen bg-[#FAF9F6] text-[#1B1A18] flex flex-col items-center justify-center px-6 py-16">
      <div className="w-full max-w-[400px]">
        <header className="mb-10 text-center">
          <h1 className="font-paper-serif text-[28px] tracking-wide font-normal text-[#1B1A18]">
            PaperReader
          </h1>
          <p className="mt-2.5 text-[13.5px] leading-relaxed text-[#7A756D]">
            从任意一篇论文出发，理清脉络，安静阅读
          </p>
        </header>

        {notice && (
          <p className="mb-4 text-center text-[12.5px] text-[#7A756D]">{notice}</p>
        )}

        {!authStatus.initialized ? (
          <form
            onSubmit={(e) => void handleSetupSubmit(e)}
            className="bg-white border border-[#E5E2DC] rounded-xl px-7 py-7 space-y-5"
          >
            <div className="space-y-4">
              <label className="block space-y-1.5">
                <span className="text-[12.5px] text-[#5C5852]">怎么称呼你</span>
                <input
                  type="text"
                  value={displayName}
                  onChange={(e) => setDisplayName(e.target.value)}
                  placeholder="例如：林清"
                  autoFocus
                  disabled={submitting}
                  className="w-full px-3.5 py-2.5 text-[14px] bg-[#FAF9F6] border border-[#E5E2DC] rounded-lg text-[#1B1A18] placeholder:text-[#A8A39A] outline-none focus:bg-white focus:border-[#ABA59B] transition-colors"
                />
              </label>

              <label className="block space-y-1.5">
                <span className="text-[12.5px] text-[#7A756D]">邮箱（可选）</span>
                <input
                  type="email"
                  value={email}
                  onChange={(e) => setEmail(e.target.value)}
                  placeholder="仅保存在本地，便于记录"
                  disabled={submitting}
                  className="w-full px-3.5 py-2.5 text-[14px] bg-[#FAF9F6] border border-[#E5E2DC] rounded-lg text-[#1B1A18] placeholder:text-[#A8A39A] outline-none focus:bg-white focus:border-[#ABA59B] transition-colors"
                />
              </label>

              <label className="block space-y-1.5">
                <span className="text-[12.5px] text-[#7A756D]">
                  访问口令（可选，留空即可直接进入）
                </span>
                <input
                  type="password"
                  value={passcode}
                  onChange={(e) => setPasscode(e.target.value)}
                  placeholder="留空则无需口令"
                  autoComplete="new-password"
                  disabled={submitting}
                  className="w-full px-3.5 py-2.5 text-[14px] bg-[#FAF9F6] border border-[#E5E2DC] rounded-lg text-[#1B1A18] placeholder:text-[#A8A39A] outline-none focus:bg-white focus:border-[#ABA59B] transition-colors"
                />
              </label>
            </div>

            {error && <p className="text-[12.5px] text-[#8F3A2B]">{error}</p>}

            <button
              type="submit"
              disabled={!canSubmitSetup}
              className="w-full py-2.5 text-[13.5px] rounded-lg bg-[#1B1A18] text-[#FAF9F6] hover:bg-[#33312D] disabled:opacity-35 disabled:cursor-not-allowed transition-opacity"
            >
              {submitting ? "正在进入…" : "进入工作台"}
            </button>
          </form>
        ) : (
          <form
            onSubmit={(e) => void handleLoginSubmit(e)}
            className="bg-white border border-[#E5E2DC] rounded-xl px-7 py-7 space-y-5"
          >
            <div className="text-center space-y-1">
              <h2 className="font-paper-serif text-[18px] font-normal text-[#1B1A18]">
                欢迎回来，{authStatus.display_name}
              </h2>
              {authStatus.email && (
                <p className="text-[12.5px] text-[#8C877E]">{authStatus.email}</p>
              )}
            </div>

            {authStatus.passcode_enabled ? (
              <label className="block space-y-1.5">
                <span className="text-[12.5px] text-[#5C5852]">访问口令</span>
                <input
                  type="password"
                  value={passcode}
                  onChange={(e) => setPasscode(e.target.value)}
                  placeholder="请输入访问口令"
                  autoFocus
                  autoComplete="current-password"
                  disabled={submitting}
                  className="w-full px-3.5 py-2.5 text-[14px] bg-[#FAF9F6] border border-[#E5E2DC] rounded-lg text-[#1B1A18] placeholder:text-[#A8A39A] outline-none focus:bg-white focus:border-[#ABA59B] transition-colors"
                />
              </label>
            ) : (
              editProfileOpen && (
                <div className="pt-1 space-y-3 border-t border-[#EFECE5]">
                  <label className="block space-y-1 pt-3">
                    <span className="text-[12px] text-[#7A756D]">称呼</span>
                    <input
                      type="text"
                      value={displayName}
                      onChange={(e) => setDisplayName(e.target.value)}
                      disabled={submitting}
                      className="w-full px-3 py-2 text-[13.5px] bg-[#FAF9F6] border border-[#E5E2DC] rounded-lg text-[#1B1A18] outline-none focus:bg-white focus:border-[#ABA59B]"
                    />
                  </label>
                  <label className="block space-y-1">
                    <span className="text-[12px] text-[#7A756D]">邮箱（可选）</span>
                    <input
                      type="email"
                      value={email}
                      onChange={(e) => setEmail(e.target.value)}
                      placeholder="留空则不保存邮箱"
                      disabled={submitting}
                      className="w-full px-3 py-2 text-[13.5px] bg-[#FAF9F6] border border-[#E5E2DC] rounded-lg text-[#1B1A18] placeholder:text-[#A8A39A] outline-none focus:bg-white focus:border-[#ABA59B]"
                    />
                  </label>
                </div>
              )
            )}

            {error && <p className="text-[12.5px] text-[#8F3A2B]">{error}</p>}

            <button
              type="submit"
              disabled={!canSubmitLogin}
              className="w-full py-2.5 text-[13.5px] rounded-lg bg-[#1B1A18] text-[#FAF9F6] hover:bg-[#33312D] disabled:opacity-35 disabled:cursor-not-allowed transition-opacity"
            >
              {submitting
                ? authStatus.passcode_enabled
                  ? "验证中…"
                  : "正在进入…"
                : authStatus.passcode_enabled
                  ? "登录"
                  : "继续阅读"}
            </button>

            {!authStatus.passcode_enabled && (
              <div className="text-center pt-0.5">
                <button
                  type="button"
                  onClick={() => {
                    setEditProfileOpen((v) => !v);
                    setError(null);
                  }}
                  className="text-[12px] text-[#8C877E] hover:text-[#1B1A18] transition-colors"
                >
                  {editProfileOpen ? "收起修改" : "修改称呼"}
                </button>
              </div>
            )}
          </form>
        )}

        <p className="mt-7 text-center text-[11.5px] text-[#A39E95]">
          所有资料与配置仅保存在本机
        </p>
      </div>
    </main>
  );
}

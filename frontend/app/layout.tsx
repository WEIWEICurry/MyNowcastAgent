import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "短临雷达研判",
  description: "历史雷达逐帧回放与短临回波风险研判",
};

export default function RootLayout({ children }: Readonly<{ children: React.ReactNode }>) {
  return <html lang="zh-CN"><body>{children}</body></html>;
}

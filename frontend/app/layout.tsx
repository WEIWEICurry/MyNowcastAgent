import type { Metadata } from "next";
import "./globals.css";
import "./workbench.css";
import "./operations.css";

export const metadata: Metadata = {
  title: "短临降水研判工作台",
  description: "交通防汛值班演练与雷达预报核查",
};

export default function RootLayout({ children }: Readonly<{ children: React.ReactNode }>) {
  return <html lang="zh-CN"><body>{children}</body></html>;
}

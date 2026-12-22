// SPDX-License-Identifier: MIT
// Copyright (c) 2026 NetPro AI Gateway contributors
/**
 * التخطيط الجذري للتطبيق: يضبط اتجاه RTL واللغة العربية وبيانات SEO والأيقونات.
 */
import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "NetPro AI Gateway — Edge Dashboard",
  description: "Next.js Dashboard for NetPro AI Gateway",
  icons: {
    icon: "/favicon.ico",
    shortcut: "/favicon-32x32.png",
    apple: "/apple-touch-icon.png",
  },
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html lang="ar" dir="rtl">
      <body className="min-h-screen bg-slate-950 text-slate-100 antialiased">
        {children}
      </body>
    </html>
  );
}

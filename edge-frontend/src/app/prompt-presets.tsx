// SPDX-License-Identifier: MIT
// Copyright (c) 2026 NetPro AI Gateway contributors
/**
 * قوائم تعليمات النظام (Prompt Presets) للدردشة: إعدادات مدمجة للبرمجة/المراجعة/الشرح
 * مع إمكانية إضافة قوائم مخصصة تُحفظ في localStorage بعد التحقق من صحتها.
 */
"use client";

import { useEffect, useState } from "react";

interface PromptPreset {
  id: string;
  name: string;
  content: string;
}

const STORAGE_KEY = "netpro_prompt_presets";
const BUILT_INS: PromptPreset[] = [
  { id: "coding", name: "مساعد البرمجة", content: "أنت مساعد برمجة دقيق. افهم المتطلبات قبل اقتراح الحل، وقدم تغييرات صغيرة قابلة للاختبار. وضح الافتراضات والمخاطر، ولا تدع نجاح اختبارات لم تنفذها. أجب بلغة المستخدم." },
  { id: "review", name: "مراجع الكود", content: "راجع الكود بحثًا عن الأخطاء والثغرات والانحدارات السلوكية. رتب النتائج حسب الخطورة واذكر موضع المشكلة وأثرها وطريقة إصلاحها. افصل النتائج المؤكدة عن الاحتمالات ولا تختلق مشاكل. أجب بلغة المستخدم." },
  { id: "explain", name: "الشرح والتعليم", content: "أنت معلم تقني. ابدأ بشرح موجز ثم قدم مثالًا عمليًا وخطوات واضحة. اشرح المصطلحات الجديدة وصرح بعدم اليقين عند الحاجة. أجب بلغة المستخدم." },
];

export default function PromptPresets({ currentPrompt, onApply, disabled }: {
  currentPrompt: string;
  onApply: (content: string) => void;
  disabled: boolean;
}) {
  const [custom, setCustom] = useState<PromptPreset[]>([]);
  const [loaded, setLoaded] = useState(false);
  const [selected, setSelected] = useState("");
  const [name, setName] = useState("");
  const [notice, setNotice] = useState("");

  useEffect(() => {
    try {
      const raw = localStorage.getItem(STORAGE_KEY);
      const parsed: unknown = raw ? JSON.parse(raw) : [];
      if (!Array.isArray(parsed) || parsed.length > 20 || !parsed.every((p) =>
        p && typeof p.id === "string" && p.id.startsWith("custom-") &&
        typeof p.name === "string" && p.name.trim().length > 0 && p.name.length <= 60 &&
        typeof p.content === "string" && p.content.trim().length > 0 && p.content.length <= 20000
      ) || new Set(parsed.map((p) => p.id)).size !== parsed.length) {
        throw new Error("Invalid stored presets");
      }
      setCustom(parsed);
      setLoaded(true);
    } catch {
      setNotice("تعذر تحميل القوالب المخصصة؛ لن تُستبدل البيانات المحفوظة. يمكنك استخدام القوالب الجاهزة.");
    }
  }, []);

  const save = (next: PromptPreset[]) => {
    try {
      localStorage.setItem(STORAGE_KEY, JSON.stringify(next));
      setCustom(next);
      return true;
    } catch {
      setNotice("تعذر حفظ القوالب في المتصفح. تحقق من مساحة التخزين وإعدادات الخصوصية.");
      return false;
    }
  };

  const preset = [...BUILT_INS, ...custom].find((p) => p.id === selected);

  return (
    <section aria-label="قوالب تعليمات المساعد" className="md:col-span-3 rounded-lg border border-slate-800 bg-slate-950/50 p-3 space-y-3">
      <div>
        <h4 className="text-xs font-semibold text-slate-200">قوالب تعليمات المساعد</h4>
        <p className="text-[11px] text-slate-400 mt-1">تطبيق القالب يستبدل System Prompt للطلبات التالية، ولا يغير الرسائل السابقة. القوالب المخصصة محفوظة في هذا المتصفح فقط.</p>
      </div>
      <div className="flex flex-wrap gap-2">
        <select
          aria-label="اختر قالب المساعد"
          value={selected}
          onChange={(e) => setSelected(e.target.value)}
          disabled={disabled}
          className="min-w-0 flex-1 rounded-lg border border-slate-800 bg-slate-950 p-2 text-xs text-slate-200"
        >
          <option value="">اختر قالبًا...</option>
          <optgroup label="قوالب جاهزة">
            {BUILT_INS.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
          </optgroup>
          {custom.length > 0 && <optgroup label="قوالبي الخاصة">
            {custom.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
          </optgroup>}
        </select>
        <button
          type="button" disabled={disabled || !preset}
          onClick={() => {
            if (!preset) return;
            if (currentPrompt.trim() && currentPrompt !== preset.content && !confirm("استبدال تعليمات المساعد الحالية بالقالب المختار؟")) return;
            onApply(preset.content);
            setNotice(`تم تطبيق قالب: ${preset.name}`);
          }}
          className="rounded-lg bg-indigo-600 px-3 py-2 text-xs disabled:opacity-40"
        >تطبيق القالب</button>
        <button
          type="button" disabled={disabled || !loaded || !custom.some((p) => p.id === selected)}
          onClick={() => {
            if (!preset || !confirm(`حذف القالب «${preset.name}»؟ لن تتغير تعليمات المحادثة الحالية.`)) return;
            if (save(custom.filter((p) => p.id !== selected))) {
              setSelected("");
              setNotice("تم حذف القالب المخصص.");
            }
          }}
          className="rounded-lg bg-slate-800 px-3 py-2 text-xs disabled:opacity-40"
        >حذف القالب</button>
      </div>
      {preset && <p dir="auto" className="text-xs whitespace-pre-wrap text-slate-400">{preset.content}</p>}
      <div className="flex flex-wrap gap-2">
        <input
          aria-label="اسم القالب الجديد" placeholder="اسم قالبك الجديد..." maxLength={60}
          value={name} onChange={(e) => setName(e.target.value)} disabled={disabled || !loaded}
          className="min-w-0 flex-1 rounded-lg border border-slate-800 bg-slate-950 p-2 text-xs text-slate-200"
        />
        <button
          type="button" disabled={disabled || !loaded || !name.trim() || !currentPrompt.trim()}
          onClick={() => {
            if (custom.length >= 20) { setNotice("الحد الأقصى 20 قالبًا مخصصًا. احذف قالبًا قبل إضافة آخر."); return; }
            if (currentPrompt.trim().length > 20000) { setNotice("الحد الأقصى لطول القالب 20000 حرف."); return; }
            if ([...BUILT_INS, ...custom].some((p) => p.name.toLowerCase() === name.trim().toLowerCase())) {
              setNotice("هذا الاسم مستخدم بالفعل. اختر اسمًا آخر."); return;
            }
            const next = { id: `custom-${crypto.randomUUID()}`, name: name.trim(), content: currentPrompt.trim() };
            if (save([...custom, next])) {
              setSelected(next.id);
              setName("");
              setNotice("تم حفظ تعليمات المساعد الحالية كقالب مخصص.");
            }
          }}
          className="rounded-lg bg-emerald-700 px-3 py-2 text-xs disabled:opacity-40"
        >حفظ التعليمات الحالية كقالب</button>
      </div>
      {notice && <p role="status" className="text-xs text-amber-200">{notice}</p>}
    </section>
  );
}

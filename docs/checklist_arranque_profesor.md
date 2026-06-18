# ✅ Checklist de arranque — Profesor ATLAS en vivo

> Imprime o ten esto a la vista las primeras sesiones. El mercado NQ abre a las
> **9:30 AM ET** (Nueva York). Convierte a tu hora local y prepárate ~15 min antes.

---

## 🟦 ANTES de la sesión (~9:15 AM ET)

- [ ] **1. Encender el motor** → doble clic en `start_atlas.bat`
      *(Es lo que alimenta los datos en vivo. Sin esto, el profesor no ve nada fresco.)*
- [ ] **2. Confirmar que IB Gateway está conectado** (la cuenta paper, puerto 4002).
      *(Es de donde sale el precio en tiempo real.)*
- [ ] **3. Abrir la app del profesor** → doble clic en `start_profesor_app.bat`
- [ ] **4. Colocar la ventana al lado de tu TradingView** (queda "siempre encima").
- [ ] **5. (Opcional) Telegram** → marca el checkbox "+ Telegram" en la app si quieres
      que las evaluaciones/lecciones también te lleguen al móvil.

---

## 🟢 VERIFICAR que funciona (la prueba clave)

- [ ] En la app, arriba debe decir **"🟢 Datos en vivo"** (no "⏸ Datos con X min…").
- [ ] El **precio NQ** se mueve y se parece al de tu TradingView
      *(puede diferir un poco por el retraso — es normal, fíjate en el contexto, no en el tick).*
- [ ] El bloque **"Coaching del momento"** muestra régimen, tendencias y "qué vigilar".

> ❗ Si dice **"⏸ Datos con X min de antigüedad"** → ATLAS o IB no están alimentando.
> Revisa que `start_atlas.bat` siga corriendo y que IB Gateway esté conectado.

---

## 🎯 DURANTE la sesión — cómo aprender

**Antes de cada operación que pienses hacer:**
- [ ] Lee el **coaching** (¿qué régimen? ¿tendencias alineadas o en conflicto?).
- [ ] En "🧪 Evalúa tu propuesta": elige **dirección**, escribe tu **tesis en una frase**,
      pon tu **stop** (y objetivo si tienes) → pulsa **Evaluar**.
- [ ] Lee las **fricciones**. No es un "no" — es para que afines. ¿Tu tesis las responde?
- [ ] Solo entonces decides TÚ y ejecutas en TradingView/tu broker.

**Reglas de oro mientras operas:**
- [ ] Respeta tu **stop** SIEMPRE. Tu trabajo es ejecutar bien el plan, no acertar.
- [ ] El profesor **nunca te dice "compra/vende"** — y eso es a propósito. Te enseña a pescar.

---

## 🔁 DESPUÉS (mismo día o siguiente)

- [ ] Pulsa **"🔁 Revisar mis decisiones"** cuando hayan pasado ≥2h.
- [ ] Lee la **lección proceso-vs-resultado**. Pregúntate en qué cuadrante caíste:

| | Salió a favor | Salió en contra |
|---|---|---|
| **Sin fricciones** | ✅ proceso sólido (repetible) | 🟦 pérdida de buen proceso (¿respetaste el stop?) |
| **Con fricciones** | ⚠️ salió bien pese al riesgo (no es proceso) | 🟥 la fricción se materializó (lección real) |

- [ ] Anota en tu cabeza: lo que importa no es ganar este trade, es **repetir buen proceso**.

---

## 🛑 Si algo falla

- **"⏸ Datos viejos"** → `start_atlas.bat` no corre o IB desconectado. Reinícialos.
- **La app no abre** → ábrela desde terminal para ver el error:
  `python -m ui.profesor_app`
- **El precio difiere mucho de TradingView** → retraso de datos (normal en feed gratis).
  Para aprender no importa. Si algún día quieres tick exacto: suscripción CME en IB (~$12/mes).

---

### Recordatorio final
El objetivo de esta etapa **no es ganar dinero** — es **desarrollar tu criterio** sesión a
sesión. El edge propio viene después; cuando tengas una hipótesis, la validamos con el harness.

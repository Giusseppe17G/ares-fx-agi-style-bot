# 2026-12-12 Daily routine, one-command diagnosis and daily status

Estado: aceptada. Toca observabilidad y operacion; no cambia la estrategia,
el riesgo ni el gate de ejecucion demo.

## Contexto

Seis semanas despues de habilitar la ejecucion demo
(`docs/decisions/2026-10-30-demo-execution-value-book.md`) el operador no vio
ninguna operacion. El sistema no permitia saber por que desde fuera:

- con `DEMO_EXECUTION_ENABLED` ausente la rutina omitia el paso demo sin
  ningun mensaje;
- la tarea programada era semanal por defecto;
- activar la demo pedia editar `bot.ini` a mano con el login correcto.

## Decision

1. `forward_doctor check` (`scripts/check_bot.ps1`): diagnostico de solo
   lectura de configuracion, MT5 (demo, login, Algo Trading), precios D1,
   ultima rutina, paso demo y posiciones del bot, con la accion a tomar.
2. `forward_doctor enable-demo` (`scripts/enable_demo_trading.ps1`): escribe
   `DEMO_EXECUTION_ENABLED=True` y el login conectado, solo si la cuenta es
   demo y la configuracion mantiene `DEMO_ONLY=True` y
   `LIVE_TRADING_APPROVED=False`; guarda copia y revierte si la carga falla.
   El script registra la tarea diaria con Telegram y corre la rutina.
3. Mensaje diario "Estado diario" (clave `forward:daily:<dia>`): posiciones
   en papel, posiciones demo del bot y estado de la demo (activa, bloqueada
   con su codigo, o desactivada con el comando para activarla).
4. `install_forward_tracking_task.ps1` usa `-Day Daily` por defecto y acepta
   `-AtLogon` (3 minutos despues de iniciar sesion).
5. `INICIAR_BOT.bat` -> `scripts/start_bot.ps1` encadena todo lo anterior sin
   comandos (entorno, datos de una vez, Telegram, MT5, activacion demo, tarea,
   rutina y diagnostico). `scripts/mt5_helpers.ps1` abre MT5 sin tocar
   Algo Trading; solo despues de verificar que la cuenta conectada es demo lo
   reinicia con una configuracion de inicio que lo enciende (esa opcion
   tambien dejaria operar a cualquier otro EA del terminal), y vuelve a
   verificar la cuenta. La rutina diaria abre MT5 si esta cerrado, sin
   encender Algo Trading, y espera a que conecte (`forward_doctor wait-mt5`).

## Seguridad

`demo_release_gate` sigue verificandose antes de cada orden; ninguna de estas
piezas puede abrir una cuenta real ni debilitar SL/TP, lotaje, riesgo abierto,
maximo de 10 posiciones, drawdown o spread. El diagnostico no envia ordenes.

## Limites honestos

La estrategia mantiene sus posiciones semanas o meses; pocas operaciones por
mes es su comportamiento esperado, no un fallo. Resultados de pocas semanas en
demo no justifican pasar a dinero real.

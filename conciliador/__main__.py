"""Flujo completo: datos sintéticos -> conciliación -> verificación -> resumen -> tablero.

Uso: python -m conciliador [--sin-ia] [--semilla 42]
"""
import argparse
import sys

from conciliador import generar_datos, motor, resumen, tablero, verificar


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--sin-ia", action="store_true", help="resumen de plantilla, sin Ollama")
    ap.add_argument("--semilla", type=int, default=42)
    a = ap.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    print("1/4 Generando datos sintéticos...")
    generar_datos.escribir(generar_datos.generar(a.semilla), motor.RAIZ / "datos")
    print("2/4 Conciliando y verificando contra los errores sembrados...")
    fallo = verificar.main()
    print("3/4 Redactando el resumen semanal...")
    _, origen = resumen.generar(usar_ia=not a.sin_ia)
    print("    ->", origen)
    print("4/4 Tablero:", tablero.construir())
    return fallo


if __name__ == "__main__":
    sys.exit(main())

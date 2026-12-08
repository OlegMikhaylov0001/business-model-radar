import typer

from bmr import config, pipeline, render, store
from bmr.models import Store

app = typer.Typer(add_completion=False, no_args_is_help=True)


@app.command()
def run(
    limit: int | None = typer.Option(None, help="Не больше N кандидатов за прогон"),
    max_cost: float = typer.Option(10.0, help="Остановиться, когда расход превысит $N"),
    model: str | None = typer.Option(None, help="Модель вместо указанной в config/radar.yaml"),
) -> None:
    """Найти кандидатов, проверить, ранжировать, пересобрать страницу."""
    import httpx

    cfg = config.load()
    if model:
        cfg = cfg.model_copy(update={"model": model})
    st = store.load()
    with httpx.Client() as http:
        info = pipeline.run(cfg, st, http=http, limit=limit, max_cost=max_cost, log=typer.echo)
    path = render.render(st, cfg)
    for note in info.notes:
        typer.echo(f"! {note}")
    typer.echo(f"Готово: {info.candidates} кандидатов, ${info.cost_usd:.2f}. Страница: {path}")


@app.command("render")
def render_cmd() -> None:
    """Пересобрать страницу из data/radar.json без вызовов модели."""
    typer.echo(render.render(store.load(), config.load()))


@app.command()
def candidates(limit: int = 10) -> None:
    """Показать, кого прогон взял бы сейчас (без вызовов модели)."""
    import httpx

    cfg = config.load()
    with httpx.Client() as http:
        found = pipeline.collect(cfg, store.load(), http, seed=pipeline.now()[:10], log=typer.echo)
    for c in found[:limit]:
        typer.echo(f"{c.id:28} {c.category or '-':40} {c.name[:60]}")


@app.command()
def recheck() -> None:
    """Перепроверить ссылки-источники критерия 5 кодом, без вызовов модели."""
    import httpx

    cfg = config.load()
    st = store.load()
    with httpx.Client() as http:
        changed = pipeline.recheck_sources(cfg, st, http, log=typer.echo)
    store.save(st)
    typer.echo(f"Изменилось карточек: {changed}. Страница: {render.render(st, cfg)}")


@app.command()
def reset() -> None:
    """Очистить data/radar.json (начать заново)."""
    store.save(Store())
    typer.echo("Очищено")


if __name__ == "__main__":
    app()

"""This module tests :mod:`dgeg_fuel.cli`; the network is faked throughout."""

from __future__ import annotations  # For postponed evaluation of annotations

import logging  # For the package logger's level
import sys  # For patching ``sys.argv`` and the streams
from pathlib import Path  # For the output and log paths
from typing import Any  # For loose arguments of a stub

import colorlog  # For spotting the colored console formatter
import fire  # For running Fire commands
import pandas as pd  # For reading the written files
import pytest  # For fixtures, parameters, patches and raised errors

from dgeg_fuel import cli as dgeg_cli  # For the CLI module under test
from fakes import (
    assert_formulas_are_text,  # For checking formula-like text
    formula_frame,  # For a frame with formula-like text
    make_client,  # For a client on the fake session
)

# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #


def test_cli_catalogues(cli: dgeg_cli._Cli) -> None:
    """This function checks that catalogue commands print tables."""
    assert "Gasolina simples 95" in fire.Fire(cli, command=["fuel-types"])
    assert "MARCA C" in fire.Fire(cli, command=["brands"])
    assert "Auto-estrada" in fire.Fire(cli, command=["station-types"])
    assert "Porto" in fire.Fire(cli, command=["districts"])
    out = fire.Fire(cli, command=["municipalities", "--district", "Lisboa"])
    assert "Oeiras" in out
    assert "Porto" not in out


def test_cli_stations_and_outputs(cli: dgeg_cli._Cli, tmp_path: Path) -> None:
    """This function checks that the stations command prints or writes every format under outputs/."""
    out = fire.Fire(
        cli,
        command=[
            "stations",
            "--fuels",
            "Gasóleo simples",
            "--municipalities",
            "Oeiras",
        ],
    )
    assert "2.049" in out
    for name in ("s.csv", "s.xlsx", "s.parquet", "s.json"):
        message = fire.Fire(
            cli, command=["stations", "--fuels", "3201,2101", "--out", name]
        )
        assert message.startswith("Wrote ")
        assert (tmp_path / "outputs" / name).exists()
    assert fire.Fire(cli, command=["stations", "--brand", "99"]) == "No rows."
    nested = tmp_path / "sub" / "x.csv"
    nested.parent.mkdir()
    fire.Fire(cli, command=["districts", "--out", str(nested)])
    assert nested.exists()


def test_cli_writes_excel_formulas_as_text(
    cli: dgeg_cli._Cli, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """This function checks that ``--out x.xlsx`` stores text starting with ``=`` as text."""
    monkeypatch.setattr(cli._dgeg, "districts", formula_frame)
    fire.Fire(cli, command=["districts", "--out", "f.xlsx"])
    assert_formulas_are_text(tmp_path / "outputs" / "f.xlsx")


def test_cli_station(cli: dgeg_cli._Cli, tmp_path: Path) -> None:
    """This function checks that the station command prints details and the price board, or writes the board."""
    out = fire.Fire(cli, command=["station", "10001"])
    assert out.startswith("MARCA A Vila Teste (MARCA A")
    assert "Calibragem de pneus" in out
    assert "1.998" in out
    fire.Fire(cli, command=["station", "10001", "--out", "board.csv"])
    assert pd.read_csv(tmp_path / "outputs" / "board.csv")[
        "station_id"
    ].unique().tolist() == [10001]


def test_cli_daily_averages(cli: dgeg_cli._Cli) -> None:
    """This function checks that the daily-averages command prints the national averages."""
    out = fire.Fire(
        cli,
        command=[
            "daily-averages",
            "--fuels",
            "2101",
            "--start",
            "2026-10-19",
            "--end",
            "2026-10-26",
        ],
    )
    assert "2026-10-24" in out
    assert "mean_price" in out


def test_main_turns_errors_into_exit_code(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """This function checks that expected errors print one line and exit with code 1."""

    def boom(*_a: Any, **_k: Any) -> None:
        msg = "Unknown fuel 'x'"
        raise ValueError(msg)

    monkeypatch.setattr(fire, "Fire", boom)
    with pytest.raises(SystemExit) as exc:
        dgeg_cli.main()
    assert exc.value.code == 1
    assert capsys.readouterr().err.strip() == "Error: Unknown fuel 'x'"


def test_configure_logging_rejects_unknown_level() -> None:
    """This function checks that a misspelled level is a clear error, not a silent default."""
    with pytest.raises(ValueError, match="log_level must be one of"):
        dgeg_cli._configure_logging("loud")


def test_configure_logging_does_not_stack_handlers() -> None:
    """This function checks that reconfiguring replaces the CLI handlers instead of adding more."""
    dgeg_cli._configure_logging("INFO")
    dgeg_cli._configure_logging("DEBUG")
    log = logging.getLogger("dgeg_fuel")
    ours = [h for h in log.handlers if getattr(h, dgeg_cli._CLI_HANDLER_FLAG, False)]
    assert len(ours) == 1
    assert log.level == logging.DEBUG


def test_configure_logging_console_goes_to_stderr(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """This function checks that console log lines go to stderr so stdout stays pipeable."""
    dgeg_cli._configure_logging("INFO")
    logging.getLogger("dgeg_fuel").info("hello from the log")
    captured = capsys.readouterr()
    assert "hello from the log" in captured.err
    assert "hello from the log" not in captured.out


def _raise_runtime_error(msg: str) -> None:
    """This function raises a ``RuntimeError`` (gives the log a real traceback)."""
    raise RuntimeError(msg)


def test_log_file_tracebacks_have_no_color(tmp_path: Path) -> None:
    """This function checks that a traceback colored on the console is written to the file as plain text."""
    log_file = tmp_path / "color.log"
    dgeg_cli._configure_logging("DEBUG", str(log_file))
    log = logging.getLogger("dgeg_fuel")
    for handler in log.handlers:
        # Force the console's colors on even though stderr is not a terminal.
        if isinstance(handler.formatter, colorlog.ColoredFormatter):
            handler.formatter.force_color = True
    with pytest.raises(RuntimeError) as info:
        _raise_runtime_error("kaboom")
    log.debug("Command failed", exc_info=(info.type, info.value, info.tb))
    text = log_file.read_text(encoding="utf-8")
    assert "RuntimeError: kaboom" in text
    assert "\x1b[" not in text


def test_configure_logging_file_gets_debug(tmp_path: Path) -> None:
    """This function checks that the log file records DEBUG lines even when the console is quieter."""
    log_file = tmp_path / "run.log"
    dgeg_cli._configure_logging("WARNING", str(log_file))
    logging.getLogger("dgeg_fuel").debug("detail for the file")
    text = log_file.read_text(encoding="utf-8")
    assert "dgeg_fuel - DEBUG - detail for the file" in text


@pytest.mark.parametrize(
    "command",
    [
        ["--log-level", "info", "districts"],
        ["districts", "--log-level", "info"],
    ],
)
def test_cli_log_level_flag(
    command: list[str],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """This function checks that --log-level works before or after the subcommand."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(dgeg_cli, "DGEGFuel", lambda: make_client()[0])
    out = fire.Fire(dgeg_cli._Cli, command=command)
    assert "Porto" in out
    assert logging.getLogger("dgeg_fuel").level == logging.INFO
    # Log lines never land on stdout.
    assert "INFO" not in capsys.readouterr().out


def test_cli_bare_log_file_goes_to_outputs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """This function checks that a bare --log-file name is written under outputs/."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(dgeg_cli, "DGEGFuel", lambda: make_client()[0])
    fire.Fire(dgeg_cli._Cli, command=["districts", "--log-file", "run.log"])
    text = (tmp_path / "outputs" / "run.log").read_text(encoding="utf-8")
    assert "GET GetDistritos" in text


def test_main_writes_traceback_to_log_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """This function checks that on an expected error the log file keeps the full traceback."""
    log_file = tmp_path / "dgeg.log"
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(dgeg_cli, "DGEGFuel", lambda: make_client()[0])
    monkeypatch.setattr(
        sys, "argv", ["dgeg-fuel", "--log-file", str(log_file), "station", "1"]
    )
    with pytest.raises(SystemExit):
        dgeg_cli.main()
    text = log_file.read_text(encoding="utf-8")
    assert "Command failed" in text
    assert "Traceback" in text


def test_cli_update_csv_station_prices(cli: dgeg_cli._Cli) -> None:
    """This function checks that update-csv keeps one station's board, given --station-id."""
    command = ["update-csv", "b.csv", "--dataset", "station-prices"]
    status = fire.Fire(cli, command=[*command, "--station-id", "10001"])
    assert status.startswith("Wrote 3 new/revised rows")
    status = fire.Fire(cli, command=[*command, "--station-id", "10001"])
    assert status.startswith("Wrote 0 new/revised rows")
    with pytest.raises(ValueError, match="needs --station-id"):
        fire.Fire(cli, command=command)


def test_cli_tidy_parquet_and_update_csv(cli: dgeg_cli._Cli, tmp_path: Path) -> None:
    """This function checks --tidy, --out .parquet and update-csv through Fire."""
    table = fire.Fire(cli, command=["stations", "--tidy"])
    assert table.splitlines()[0].split() == [
        "date",
        "station_id",
        "fuel",
        "value",
        "unit",
    ]
    out = fire.Fire(
        cli,
        command=["daily-averages", "--start", "2026-10-19", "--end", "2026-10-26",
                 "--tidy", "--out", "pmd.parquet"],
    )  # fmt: skip
    assert out == f"Wrote {Path('outputs') / 'pmd.parquet'}"
    assert "variable" in pd.read_parquet(tmp_path / "outputs" / "pmd.parquet").columns
    board = fire.Fire(cli, command=["station", "10001", "--tidy", "--out", "b.csv"])
    assert board == f"Wrote {Path('outputs') / 'b.csv'}"

    status = fire.Fire(
        cli,
        command=["update-csv", "u.csv", "--start", "2026-10-19", "--end",
                 "2026-10-26"],
    )  # fmt: skip
    assert status == f"Wrote 4 new/revised rows -> {Path('outputs') / 'u.csv'}"
    status = fire.Fire(
        cli, command=["update-csv", "s.csv", "--dataset", "stations", "--tidy"]
    )
    assert status.startswith("Wrote 3 new/revised rows")


def test_cli_update_csv_station_filters(
    cli: dgeg_cli._Cli, monkeypatch: pytest.MonkeyPatch
) -> None:
    """This function checks that update-csv passes the filters of the station search on."""
    client, session = make_client()
    monkeypatch.setattr(cli, "_dgeg", client)
    fire.Fire(
        cli,
        command=["update-csv", "p.csv", "--dataset", "stations", "--fuels", "2101",
                 "--brand", "MARCA A", "--station-type", "2", "--district", "Lisboa",
                 "--municipalities", "Oeiras,Lisboa"],
    )  # fmt: skip
    query = next(p for endpoint, p in session.calls if endpoint == "PesquisarPostos")
    assert query["idsTiposComb"] == "2101"
    assert query["idMarca"] == "5"
    assert query["idTipoPosto"] == "2"
    assert query["idDistrito"] == "11"
    assert query["idsMunicipios"] == "161,156"


@pytest.mark.parametrize("dataset", ["daily_averages", "station-prices"])
@pytest.mark.parametrize(
    "option", ["--brand", "--station-type", "--district", "--municipalities"]
)
def test_cli_update_csv_refuses_a_filter_of_another_dataset(
    cli: dgeg_cli._Cli, tmp_path: Path, dataset: str, option: str
) -> None:
    """This function checks that a filter of the station search is refused elsewhere, before a file is written."""
    command = ["update-csv", "p.csv", "--dataset", dataset, "--station-id", "10001"]
    with pytest.raises(ValueError, match=f"{option} is an option of stations"):
        fire.Fire(cli, command=[*command, option, "1"])
    assert not (tmp_path / "outputs" / "p.csv").exists()


@pytest.mark.parametrize("dataset", ["daily_averages", "stations"])
def test_cli_update_csv_refuses_a_station_id_of_another_dataset(
    cli: dgeg_cli._Cli, tmp_path: Path, dataset: str
) -> None:
    """This function checks that --station-id is refused where it would be ignored, before a file is written."""
    command = ["update-csv", "p.csv", "--dataset", dataset, "--station-id", "10001"]
    with pytest.raises(ValueError, match="--station-id is an option of station_prices"):
        fire.Fire(cli, command=command)
    assert not (tmp_path / "outputs" / "p.csv").exists()


def test_utf8_pipes(monkeypatch: pytest.MonkeyPatch) -> None:
    """This function checks that piped standard streams are switched to UTF-8."""

    class Stream:
        def __init__(self) -> None:
            """This method starts in the Windows ANSI code page."""
            self.encoding = "cp1252"

        @staticmethod
        def isatty() -> bool:
            """This method pretends to be a pipe."""
            return False

        def reconfigure(self, encoding: str) -> None:
            """This method takes the new encoding."""
            self.encoding = encoding

    piped = Stream()
    monkeypatch.setattr("dgeg_fuel.cli.io.TextIOWrapper", Stream)
    monkeypatch.setattr(sys, "__stdout__", piped)
    monkeypatch.setattr(sys, "__stderr__", None)
    dgeg_cli._utf8_pipes()
    assert piped.encoding == "utf-8"


def test_cli_runs_main_and_returns_none(monkeypatch: pytest.MonkeyPatch) -> None:
    """This function checks that the console-script target sets up the pipes, runs main and returns None."""
    calls: list[str] = []
    monkeypatch.setattr(dgeg_cli, "_utf8_pipes", lambda: calls.append("pipes"))
    monkeypatch.setattr(dgeg_cli, "main", lambda: calls.append("main"))
    dgeg_cli.cli()
    assert calls == ["pipes", "main"]

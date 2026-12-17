#  BPL Software
#  Copyright (C) 2025 RTX BBN Technologies Inc. All Rights Reserved
#  Contract No: N6523624C8010
#  Contractor Name: RTX BBN Technologies Inc.
#  Contractor Address: 10 Moulton Street, Cambridge, Massachusetts 02138
#
#  The U.S. Government's rights to use, modify, reproduce, release, perform, display, or disclose these technical data and software are defined in the Rights in Technical Data—Other Than Commercial Products and Commercial Services clause, DFARS 252.227-7013, and the Rights in Other Than Commercial Computer Software and Other Than Commercial Computer Software Documentation clause, DFARS 252.227-7014, contained in the above identified contract.
#
#  WARNING: This document contains technical data and / or technology whose export or disclosure to Non-U.S. Persons, wherever located, is restricted by the International Traffic in Arms Regulations (ITAR) (22 C.F.R. Section 120-130) or the Export Administration Regulations (EAR) (15 C.F.R. Section 730-774). This document CANNOT be exported (e.g., provided to a supplier outside of the United States) or disclosed to a Non-U.S. Person, wherever located, until a final jurisdiction and classification determination has been completed and approved by Raytheon, and any required U.S. Government approvals have been obtained. Violations are subject to severe criminal penalties.
#
#  DISTRIBUTION STATEMENT D: Distribution authorized to Department of Defense and U.S. DoD contractors only (Critical technology), 16 February 2024. Other requests for this document shall be referred to the DARPA Information Innovation Office.
#
#  The U.S. Government retains unlimited data/computer software rights to this item unless this item is identified as technical data or computer software to be furnished with restrictions in the above identified contract.
#  Notice: Markings. Any reproduction of this computer software, computer software documentation, or portions thereof must also reproduce the markings contained herein

import json
import logging
import os

from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Any, Callable

from dataclasses_json import dataclass_json
from ..runners.maude_runner import maude_runner
from ..runners.smc_runner import smc_runner

from maude_hcs.result import SimParams

logger = logging.getLogger(__name__)

class TestRunner(Enum):
    """Enum to indicate which test runner a TestConfig should use"""
    MAUDE = "maude"
    SMC = "smc"

    __test__ = False

    def to_func(self) -> Callable:
        match self:
            case TestRunner.MAUDE: return maude_runner
            case TestRunner.SMC: return smc_runner
            case _: raise Exception("invalid TestRunner")

@dataclass_json
@dataclass(frozen=True)
class RunConfig:
    """Args for the entire test run, mostly set through command-line args"""
    temp_dir: Path

    runner: TestRunner | None

    composition: bool = False
    characterization: bool = False
    known_answer: bool = False

    # log_level: None = None
    # log_filter: None = None
    pp: bool = False

    build_only: bool = False
    persist: bool = False
    results_dir: str | None = None

    override_run_time: int | None = None
    timeout: int | None = None
    partial_smc_comp : bool = False

    def __post_init__(self) -> None:
        assert not (self.characterization and self.known_answer), "cannot select both only characterization and only known-answer"

@dataclass_json
@dataclass(frozen=False)
class GenArgs:
    """Arguments passed to generate_cp3"""
    params: SimParams

    feats:  list[str] | None = None
    vpts:   list[str] | None = None

    parallelize_baseline:       bool = False
    confidentiality:            bool = False
    performance:                bool = False

    cp4: bool = False


@dataclass_json
@dataclass(frozen=True)
class BuildConfig:
    """Contains the arguments we need to generate a full testing environment from a starting context.

    Args:
        name (str): A human-readable name for this config, which is taken directly from the filename
        markov_dirs (list[str]): All the directories that should have their markov json files converted to maude
        gen_args (dict): Arguments for cp3 maude generation
    """

    name: str
    markov_v1_dirs: tuple[tuple[str, str], ...]
    markov_v2_dirs: tuple[tuple[str, str], ...]
    gen_args: GenArgs

@dataclass_json
@dataclass(frozen=True)
class Context:
    """Represents a testing context in which we can run our actual tests. In particular, self.directory contains the files and context
    we need to run the tests defined by the tests.json within that directory.

    Args:
        name (str): A human-readable name for the context. This is used for display and for labeling regression test files
        directory (str): The directory where the context resides relative to <repo_root>/tests/contexts
    """
    name:               str
    directory:          Path

    def _load_test_cfgs_by_runner(self, runner: TestRunner, build_cfgs: dict[str, BuildConfig]) -> list["TestConfig"]:
        test_cfgs: list[TestConfig] = []
        path = self.directory / "tests" / f"{runner.value}.json"

        if path.is_file():
            logger.info(path.read_text())
            tests = json.loads(path.read_text())

            for test in tests:
                assert isinstance(test, dict)
                tags = []
                if "name" in test:
                    tags.append(test["name"])
                if "tags" in test:
                    tags += test["tags"]
                tags.append(test["build_cfg"])

                cfg = TestConfig(
                    ctx=self,
                    tags=tags,
                    desc=test.get("desc"),
                    expected=test.get("expected", None),
                    expected_file=test.get("expected_file", None),
                    runner=runner,
                    build_cfg=build_cfgs[test["build_cfg"]],
                    arg=test.get("arg", {}),
                    obtained_file=test.get("obtained_file", None)
                )
                assert all(map(lambda t: isinstance(t, str), cfg.tags))
                assert isinstance(cfg.desc, str | None)
                assert isinstance(cfg.expected, str | None)
                assert isinstance(cfg.expected_file, str | None)
                assert isinstance(cfg.obtained_file, str | None)
                test_cfgs.append(cfg)

        # Add indices to disambiguate multiple tests with the same id
        test_cfgs_by_id = {}
        for cfg in test_cfgs:
            same_id = test_cfgs_by_id.setdefault(cfg.mk_id(), [])
            same_id.append(cfg)
        
        for id in test_cfgs_by_id:
            for i, cfg in enumerate(test_cfgs_by_id[id]):
                cfg._idx = i

        return test_cfgs

    def get_test_cfgs(self) -> list["TestConfig"]:
        build_cfgs = {}
        test_cfgs = []

        for root, _, files in os.walk(os.path.join(self.directory, 'build_cfgs')):
            for file in sorted(files):
                path = Path(root) / file
                
                # Skip hidden files (like .DS_Store)
                if file.startswith("."):
                    continue

                # error on unexpected non-json files
                if not file.endswith(".json"):
                    raise RuntimeError(f"found non-json file {file} in build_cfgs")
                
                d = json.loads(path.read_text())
                gen_args_d = d["gen_args"]

                # Just called with "markov_v1_dirs" and "markov_v2_dirs"
                def mk_markov_dirs(key):
                    if key in d: return tuple([tuple(l) for l in d[key]])
                    else: return ()

                build_cfgs[path.stem] = BuildConfig(
                    path.stem,
                    mk_markov_dirs("markov_v1_dirs"),
                    mk_markov_dirs("markov_v2_dirs"),
                    GenArgs(
                        SimParams(
                            gen_args_d["yaml_file"],
                            run_time=gen_args_d["run_time"],
                            baseline_time=gen_args_d.get("baseline_time", 0),
                            hcs_delay=gen_args_d.get("hcs_delay", 10),
                            tgen_delay=gen_args_d.get("tgen_delay", 1),
                            no_tgens=gen_args_d.get("no_tgens", False)
                        ),
                        feats=gen_args_d.get("feats", None),
                        vpts=gen_args_d.get("vpts", None),
                        parallelize_baseline=gen_args_d.get("parallelize_baseline", False),
                        confidentiality=gen_args_d.get("confidentiality", False),
                        performance=gen_args_d.get("performance", False),
                        cp4=gen_args_d.get("cp4", False),
                    )
                )

        test_cfgs.extend(self._load_test_cfgs_by_runner(TestRunner.MAUDE, build_cfgs))
        test_cfgs.extend(self._load_test_cfgs_by_runner(TestRunner.SMC, build_cfgs))

        return test_cfgs

@dataclass_json
@dataclass
class TestConfig:
    """Defines a configuration for running a specific Maude test (regression or expected) within some Context.

    Args:
        ctx (Context): the Context within which this test is defined
        name (str): A human-readable name for this test. This is used for display and for labeling regression test files
        desc (str): A human-readable description for the purpose and implementation of this test
        runner (TestRunner): which python function to use to run the test.
        build_cfg (dict): args to use when generating markov maude files and the main maude test file
        arg (str): arbitrary object to be passed to the maude runner. Typically includes a predicate or expression to evaluate for the test.
        expected (dict | None): expected value for this test, or None if this is a regression test
    """
    ctx:            Context
    tags:           list[str]
    runner:         TestRunner
    build_cfg:      BuildConfig
    arg:            Any
    desc:           str | None = None
    expected:       str | None = None
    expected_file:  Path | None = None
    obtained_file:  Path | None = None

    # For disambiguating tests that would otherwise have identical ids
    _idx:           int | None = None

    # Prevent pytest from collecting this class
    __test__:   bool = False

    def __post_init__(self) -> None:
        assert self.expected is None or self.expected_file is None, "TestConfig should not set both expected and expected_file"

    def mk_id(self) -> str:
        base = f"{self.ctx.name}+{self.runner.value}"

        if self.tags == []:
            tag_suffix = ""
        else:
            tag_suffix = f"[{",".join(self.tags)}]"

        if self._idx is None:
            idx_suffix = ""
        else:
            idx_suffix = f"-{self._idx}"

        return f"{self.ctx.name}+{self.runner.value}{tag_suffix}{idx_suffix}"

class TestManager:
    __test__ = False

    def __init__(self, directory: Path = Path('./tests/contexts')):
        self.contexts_directory = directory.resolve()
        self.contexts = self._get_contexts()
        self.test_cfgs = []

        for ctx in self.contexts:
            self.test_cfgs.extend(ctx.get_test_cfgs())
    
    def characterization_test_cfgs(self) -> list[TestConfig]:
        ret = [cfg for cfg in self.test_cfgs if (cfg.expected is None and cfg.expected_file is None)]
        return ret

    def known_answer_test_cfgs(self) -> list[TestConfig]:
        ret = [cfg for cfg in self.test_cfgs if (cfg.expected is not None or cfg.expected_file is not None)]
        return ret

    def _get_contexts(self) -> list[Context]:
        ctxs = []

        for ctx_dir_name in sorted(os.listdir(self.contexts_directory)):
            ctx_dir = self.contexts_directory / ctx_dir_name
            if os.path.isdir(ctx_dir):
                if (ctx_dir / "tests").is_dir():
                    ctxs.append(Context(ctx_dir_name, ctx_dir))

        return ctxs
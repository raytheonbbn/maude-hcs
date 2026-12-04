import sys
from dataclasses import dataclass, field
from pathlib import Path
import logging
from enum import Flag, auto

logger = logging.getLogger(__name__)

class QueryGroup(Flag):
    """Indicates which group(s) of queries we should generate"""
    LATENCY = auto()
    GOODPUT = auto()
    INTEGRITY = auto()
    AVAILABILITY = auto()
    CONFIDENTIALITY = auto()
    PERFORMANCE = LATENCY | GOODPUT | INTEGRITY | AVAILABILITY
    ALL = CONFIDENTIALITY | PERFORMANCE

@dataclass(kw_only=True)
class Config:
    feats: dict[str, str] = field(default_factory=dict)
    vants: list[str] = field(default_factory=list)
    clients: list[str] = field(default_factory=list)

    delay: int = 0
    window_size: int = 900
    max_win: int = 10

    group: QueryGroup = QueryGroup.ALL

class Lines:
  def __init__(self, *args, indent=0):
    lines = []
    for arg in args:
      if isinstance(arg, Lines):
        lines += arg.lines
      else:
        lines += [str(arg)]
    self.lines = [(" " * (indent*4)) + line for line in lines]

  def join(self, other):
    return Lines(*(self.lines + other.lines))

  def indent(self, indent=1):
    return Lines(*self.lines, indent=indent)

  def __str__(self):
     return '\n'.join(self.lines)

def int_to_float_str(i: int) -> str:
   return f"{i:.1f}"

def get_prefix_start_end(cfg: Config, win: int, cum: bool) -> tuple[str, int, int]:
    if cum:
        prefix = "cumulative"
        start = 0
        end = (win+1) * cfg.window_size
    else:
        prefix = "independent"
        start = win * cfg.window_size
        end = (win+1) * cfg.window_size
    return (prefix, start, end)

def mk_latency_query_chunk(cfg: Config, win: int, cum: bool) -> Lines:
    prefix, i_start, i_end = get_prefix_start_end(cfg, win, cum)
    real_start, real_end = int_to_float_str(i_start + cfg.delay), int_to_float_str(i_end + cfg.delay)
    if win == 0 and not cum:
        # this indep is a duplicate of cum 
        logger.info("skipping independent win %s: %s", win, prefix)
        return Lines()
    return Lines(
        f'eval E[s.rval("getMinLatency(getMonitor(C), {real_start}, {real_end})")]; // {prefix} latency0 {i_start} {i_end}',
        f'eval E[s.rval("getPercentileLatency(getMonitor(C), {real_start}, {real_end}, 25)")]; // {prefix} latency25 {i_start} {i_end}',
        f'eval E[s.rval("getPercentileLatency(getMonitor(C), {real_start}, {real_end}, 50)")]; // {prefix} latency50 {i_start} {i_end}',
        f'eval E[s.rval("getPercentileLatency(getMonitor(C), {real_start}, {real_end}, 75)")]; // {prefix} latency75 {i_start} {i_end}',
        f'eval E[s.rval("getMaxLatency(getMonitor(C), {real_start}, {real_end})")]; // {prefix} latency100 {i_start} {i_end}',
    )

def mk_goodput_query_chunk(cfg: Config, win: int, cum: bool) -> Lines:
    prefix, i_start, i_end = get_prefix_start_end(cfg, win, cum)
    real_start, real_end = int_to_float_str(i_start + cfg.delay), int_to_float_str(i_end + cfg.delay)
    if win == 0 and not cum:
        # this indep is a duplicate of cum 
        logger.info("skipping independent win %s: %s", win, prefix)
        return Lines()
    return Lines(
        f'eval E[s.rval("getGoodput(getMonitor(C), {real_start}, {real_end})")]; // {prefix} goodput {i_start} {i_end}',
    )

def mk_global_integrity_chunk(cfg: Config, win: int, cum: bool) -> Lines:
    prefix, i_start, i_end = get_prefix_start_end(cfg, win, cum)
    real_start, real_end = int_to_float_str(i_start + cfg.delay), int_to_float_str(i_end + cfg.delay)
    if win == 0 and not cum:
        # this indep is a duplicate of cum 
        logger.info("skipping independent win %s: %s", win, prefix)
        return Lines()
    return Lines(
        f'eval E[s.rval("getSystemIntegrity(getMonitor(C), getIrcSrv(C), {real_start}, {real_end})")]; // {prefix} integrity {i_start} {i_end}',
    )
   
def mk_client_integrity_chunk(cfg: Config, win: int, cum: bool, client: str) -> Lines:
    prefix, i_start, i_end = get_prefix_start_end(cfg, win, cum)
    real_start, real_end = int_to_float_str(i_start + cfg.delay), int_to_float_str(i_end + cfg.delay)
    if win == 0 and not cum:
        # this indep is a duplicate of cum 
        logger.info("skipping independent win %s: %s", win, prefix)
        return Lines()
    return Lines(
        f'eval E[s.rval("getClientIntegrity(getMonitor(C), getIrcSrv(C), {client}, {real_start}, {real_end})")]; // {prefix} integrity {i_start} {i_end} {client}',
    )

def mk_availability_chunk(cfg: Config, win: int, cum: bool) -> Lines:
    prefix, i_start, i_end = get_prefix_start_end(cfg, win, cum)
    real_start, real_end = int_to_float_str(i_start + cfg.delay), int_to_float_str(i_end + cfg.delay)
    if win == 0 and not cum:
        # this indep is a duplicate of cum 
        logger.info("skipping independent win %s: %s", win, prefix)
        return Lines()
    return Lines(
        f'eval E[s.rval("getMTBF(getMonitor(C), 16.0, {real_start}, {real_end})")]; // {prefix} availability {i_start} {i_end}',
    )

def all_queries(cfg: Config) -> Lines:
    win_range = range(cfg.max_win)
    bool_range = [True, False]

    return Lines(
       *[mk_latency_query_chunk(cfg, win, True) for win in win_range] if cfg.group & QueryGroup.LATENCY else [],
       *[mk_goodput_query_chunk(cfg, win, True) for win in win_range] if cfg.group & QueryGroup.GOODPUT else [],
       *[mk_global_integrity_chunk(cfg, win, True) for win in win_range] if cfg.group & QueryGroup.INTEGRITY else [],
       *[mk_client_integrity_chunk(cfg, win, True, client) for win in win_range for client in cfg.clients] if cfg.group & QueryGroup.INTEGRITY else [],
       *[mk_availability_chunk(cfg, win, True) for win in win_range] if cfg.group & QueryGroup.AVAILABILITY else [],
    )

def write_all_queries_to_file(cfg: Config, path: Path):
    with open(path, "w") as f:
       f.write(str(all_queries(cfg)))

if __name__ == "__main__":
    output_file = sys.argv[1]
    feats = {
        "dnsQueryRate": "dns_query_rate",
        "dnsQuerySize": "dns_query_size_mean",
        "dnsRespSize": "dns_response_size_mean",
        "tcpUpRate": "tcp_upload_rate",
        "tcpDownRate": "tcp_download_rate",
        "tcpUpToDownRate": "tcp_upload_download_ratio",
        "tcpOutPktRate": "tcp_outgoing_packet_rate",
        "tcpInPktRate": "tcp_incoming_packet_rate",
        "tcpOutToInPktRate": "tcp_packet_upload_download_ratio",
        "tcpPktSizeStdDev": "packet_size_std_dev",
        "tcpPktSize": "packet_size_mean",
        "tcpPktInterarrival": "packet_interarrival_mean",
        "tcpDirectionChange": "direction_change_count",
        "tcpActiveFlow": "active_flow_count",
        "tcpNewCnx": "tcp_new_conn_count",
    }
    vants = [
        "ixpN",
        "masN",
        "dnsN",
        "minN",
        "srvN",
        "cl[1]",
        "cl[2]",
        "cl[3]",
        "cl[4]",
        "cl[5]",
    ]
    clients = []
    cfg = Config(feats=feats, vants=vants, clients=clients)
    write_all_queries_to_file(cfg, Path(output_file))
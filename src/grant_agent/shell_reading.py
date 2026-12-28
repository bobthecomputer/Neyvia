"""What a shell command would do outside the project, read the way a shell reads it.

owner_trust decides whether the person must see an approval card. Word patterns alone miss a command that is only spelled
differently: /bin/rm, \\rm, ${HOME}, "cd ~ && rm -rf Documents", find -delete, a second line, $( ), bash -c "...". This
module splits a command into its simple commands, follows cd and plain variables, and looks at each one. Nothing is run and
no file is read or changed; folders are only resolved, and listed where a pattern or find -L may lead through a link.

It is a safety net under chats with Full access, for careless spelling, and no sandbox: a program that means to get past it can,
and what a script file or a program does by itself is not seen here. So it is not grown spelling by spelling. Where
the meaning depends on something only the running command knows, the answer leans towards asking. That includes the folder:
after a change of folder or drive that cannot be followed for certain, every relative delete and every push asks. When a cd
may not have happened (it failed, or stands behind a condition), reading goes on from the folder that is outside the project.
Not followed: the second round of a loop, a function that deletes and is called after a cd, and aliases made in the same command.

- ``read(...)`` gives what was found: a delete outside the project, pushes, and each simple command in plain spelling.
- ``unwrapped(...)`` gives the command inside /bin/zsh -lc '...', which is how Codex sends each one.
- ``repeatable(...)`` says whether the same text means the same action each time, so it may become a standing permission.
"""
from __future__ import annotations

import base64
import codecs
import fnmatch
import os
import re
from dataclasses import dataclass, field, replace
from os import scandir

UNKNOWN = "\x03"  # a value only the running command knows
OWN = "\x02"      # a path that is known to be fine: listed from inside the project, or a temporary folder it just made
_TEMP = OWN + "temp"  # a temporary file that it just made; the folder around it is not its own
_QUOTE = "\x04"   # sh: stands before a $ or a nested command in double quotes, whose value stays one word
_SPLIT = "\x05"   # sh: where the shell takes a value apart into words
_DOLLAR = "\x06"  # a $ that is no variable of the shell
_HOLES = 0xE000   # a private-use letter inside a word stands for the nested command of that number
_MOST_HOLES = 6000
_MOST_WORK = 20_000   # values and paths looked at for one command; a longer one is not read to the end
_MOST_ENTRIES = 50_000  # names looked at in the project's folders for one command
_LONGEST = 4096       # longer than any path: such a word is a text

_PLAIN = re.compile(r"[\w./:=,+%@~\[\]*?!-]+")
_QUOTED = re.compile(r"[^\"\\$`}]+")
_HEREDOC = re.compile(r"<<(-?)[ \t]*(?:'([^'\n]*)'|\"([^\"\n]*)\"|(\\?)([^\s;&|<>()'\"\\]+))")
_ARITHMETIC = re.compile(r"\$?\(\((?:[^()`$]|\$\w|\((?:[^()`$]|\$\w){0,200}\)){0,1000}\)\)")
_REDIRECT = re.compile(r"&?>>?[|&]?|<[>&]?")
_JOIN = re.compile(r"&&|\|\||\|&|;;?&?|[;&|]")
_HOLE = re.compile("[\ue000-\uf8ff]")
_BRACES = re.compile(r"(?<!\$)\{([^{}]*,[^{}]*)\}")
_NESTED = re.compile("\x04?[\ue000-\uf8ff]")
_FILLED_IN = re.compile("(?<!\x04)[$\ue000-\uf8ff]")  # outside quotes: what it gives is split into words
_OTHER_VARIABLE = re.compile("\x04?\\$\\{[^}]*\\}?")  # ${!X}, ${=X}
_VARIABLE = re.compile(r"\x04?\$\{(?:env:)?(\w+)([^}]*)\}|\$env:(\w+)|\x04?\$(\w+|[@*])", re.I)
_PERCENT = re.compile(r"%(\w+)%")
_LOOPED = re.compile(r"%%?(?:~[a-z]*)?([A-Za-z])(?!\w)(?!%)")  # cmd: %i, %%i and %~fi in for %i in (...)
_SPACE = re.compile(r"\$\{IFS\}|\$IFS\b")  # rm${IFS}-rf${IFS}x
_ASSIGN = re.compile(r"(\w+)(\[[^\]]*\])?(\+)?=")
_ASSIGN_WINDOWS = re.compile(r"\$?(?:env:)?(\w+)=", re.I)
# PowerShell: what stands in front of = and += ($d, ${d}, $script:d, [string[]]$d, $d[0], $p.Path), and what may stand before a list.
_TARGET = re.compile(r"(?:\[[\w.,\[\]]+\])*\$\{?(?:(?:global|script|local|private|using|env|variable):)?(\w+)\}?([.\[].*)?", re.I | re.S)
_CASTS = re.compile(r"(?:\[[\w.,\[\]]+\])+")
_LIST = re.compile(r"(?:\[[\w.,\[\]]+\])*@?")
_ADDS = re.compile(r"\$(\w+)\.(?:add|insert|push|enqueue|set)\w*", re.I)  # $d.Add('x')
# A value that is really a command or a .NET member, so what it gives is not known: $d = Get-Location, [Environment]::CurrentDirectory
_GIVES = re.compile(r"(?:get|read|resolve|select|find|join|split|import|receive|new|invoke|convert\w*|where|sort)-[a-z]+|\[[\w.,\[\]]+\]::.*", re.I | re.S)
_WORKED = re.compile(r"\+|-[ci]?(?:replace|split|join)|\{\d", re.I)  # 'a','b'+'..' and '{0}','b'-f'..' are one word here
_NAMES_ONE = re.compile(r"-(?:ov|outv\w*|pv|pipelinev\w*|ev|errorv\w*|wv|warningv\w*|iv|informationv\w*|var\w*)(?::(.*))?", re.I)  # -OutVariable d
_MEMBER = re.compile(r"(\$\{?(?:env:)?\w+\}?)(?:\[[^\]]*\]|\.\w+)+")  # $d[1], $p.Path
_SEVERAL = re.compile(r"\s+(?=/|\.\.(?:/|\s|$))")  # sh takes d="dist /x" as two names when $d stands without quotes
_VARIABLES = {"set-variable", "sv", "set", "new-variable", "nv", "clear-variable", "clv", "remove-variable", "rv", "set-item", "si"}
# Windows: "D:" as a command goes to that drive, and a command and its path or switches may be one word: cd.. cd\x cd/d rd/s/q
_DRIVE = re.compile(r"[A-Za-z]:[\\/]?")
_GLUED = re.compile(r"(cd|chdir|pushd)(\.{1,2}(?:[\\/].*)?|[\\/~].*)|(rd|rmdir|del|erase)(?=[./\\])((?:/[A-Za-z](?::[\w-]*)?)*)([.\\].*)?",
                    re.I | re.S)
# Data:\x and HKCU:\x lie on a drive that only PowerShell knows; the four named here hold nothing but this shell's own values.
_OTHER_DRIVE = re.compile(r"(?!(?:env|variable|function|alias):)[\w.\\-]{2,}:", re.I)

_KEYWORDS = {"if", "then", "elif", "else", "fi", "while", "until", "do", "done", "time", "!", "{", "}", "esac", "try", "finally"}
_ENDS = (["fi"], ["done"], ["esac"], ["}"])
_CD = {"cd", "chdir", "pushd", "sl", "set-location", "push-location"}
_POPS = {"popd", "pop-location"}
_DELETES = {"rm", "rmdir", "unlink", "shred", "srm", "trash", "trash-put", "rimraf", "del", "erase", "rd", "ri", "remove-item"}
_MOVES = {"mv", "move", "mi", "move-item"}
_SHELLS = {"sh", "bash", "zsh", "dash", "ksh", "fish", "su"}
_POWERSHELLS = {"powershell", "pwsh"}
_EVALS = {"eval", "iex", "invoke-expression"}
# Programs that write a text from somewhere else, and those that take one out of a code such as base64 when told to. eval of what
# another program writes (ssh-agent, brew shellenv, direnv hook) is how those are set up.
_FETCHES = {"curl", "wget", "wget2", "aria2c", "http", "https", "xh", "nc", "ncat", "ssh", "irm", "iwr", "invoke-restmethod", "invoke-webrequest"}
_DECODES = {"base64": r"-\w*[dD]\w*|--decode", "gbase64": r"-\w*d\w*|--decode", "base32": r"-\w*[dD]\w*|--decode", "xxd": r"-\w*r\w*",
            "openssl": r"-d", "uudecode": r".*"}
_FETCHING = re.compile(r"\.Download(?:String|Data)|::FromBase64String", re.I)
_CODE = {"python", "python3", "py", "node", "deno", "bun", "ruby", "perl", "php", "tsx", "ts-node"}
_AWKS = {"awk", "gawk", "mawk", "nawk"}
# Programs that start the program named after their own options.
_WRAPPERS = {"sudo", "doas", "env", "command", "builtin", "exec", "nohup", "nice", "ionice", "timeout", "gtimeout", "caffeinate",
             "stdbuf", "setsid", "busybox", "arch", "chroot", "watch", "start", "start-process", "wsl", "gio", "xargs", "gxargs",
             "parallel", "npx", "bunx", "pnpx", "dlx", "gtime", "script", "unbuffer", "coproc", "wt"}
# The same, but what they start is mostly the project's own tool, so they may be learned.
_RUNNERS = {"uv", "poetry", "pipenv", "pdm", "hatch", "rye", "conda", "mamba", "micromamba", "direnv"}
# Options that name the folder in which such a program starts the other one: -WorkingDirectory D:\x, --chdir=/x
_STARTS_IN = re.compile(r"(?:-wo\w*|-wd|--(?:wd|cd|cwd|chdir|directory))(?:[:=](.+))?", re.I | re.S)
_STARTS_IN_OF = {"env": re.compile(r"-C(.+)?", re.S), "sudo": re.compile(r"-D(.+)?", re.S), "start": re.compile(r"/d(.+)?", re.I | re.S),
                 "wt": re.compile(r"(?:-d|--startingDirectory)(?:=(.+))?", re.I | re.S), "forfiles": re.compile(r"/{1,2}p()", re.I)}
_JOBS = {"start-job", "sajb", "start-threadjob"}
_ELSEWHERE = re.compile(r"-(?:cn|com\w*|con\w*|se\w*|h\w*|vm\w*)(?::.*)?", re.I | re.S)  # Invoke-Command -ComputerName, -Session
_OWNER = re.compile(r"(?:^|[\]!])([$\x03\ue000-\uf8ff].*)", re.S)  # the $f in $f.Delete(), [void]$f.Delete() and $($f).Delete()
# A method of .NET or COM that removes or moves away what stands in front of it ($f.Delete(), (gci x).ForEach('Delete')) or, for the
# class methods and those that name a file or folder, what its first argument names ([IO.File]::Delete('x'), $fso.DeleteFolder('x')).
_CALL = re.compile(r"(::|\??\.)(?:(delete|moveto)|(foreach|invokeverb(?:ex)?)|(move|movehere|(?<=file\]::)replace|(?:delete|move)(?:file|folder|directory)))(?:\.invoke)?$", re.I)
_CALLED = re.compile(r"delete|moveto", re.I)
# PowerShell's own switches and options: what stands behind them is no path of the command.
_ON_OFF = re.compile(r"-(?:r\w*|fo\w*|conf\w*|cf|wh\w*|wi|v\w*|vb|d(?:b|eb\w*)|pass\w*)", re.I)
_OPTION = re.compile(r"-(?:fi\w*|inc\w*|exc\w*|cred\w*|st\w*|ea|error\w*|ev|wa|wv|warning\w*|infa|iv|informationa\w*|informationv\w*|"
                     r"ov|outv\w*|ob|outb\w*|pv|pipelinev\w*|proga\w*)", re.I)
_NAMES_PATH = re.compile(r"-(?:pa|pat|path|l\w*|ps\w*)", re.I)
_INTO = re.compile(r"-des?\w*", re.I)
_SAME = re.compile(r"(?:\[[^\]]*\]|\.(?:fullname|path|providerpath|pspath|name|value|tostring|trim\w*))+", re.I)  # still the name it was
# Members of a file or folder that lead away from it: (gi .).Parent, $f.LinkTarget. A mark for the project's own files stands before them.
_AWAY = re.compile(r"\x02[\w.\[\]]*\.(?:parent|root|\w*target|psparentpath|psdrive)\b|" + _TEMP + r"[\w.\[\]]*\.directory", re.I)
_OWN_FILE = re.compile(r"\[(?:System\.)?IO\.Path\]::GetTempFileName", re.I)  # PowerShell's mktemp, as New-TemporaryFile is
_LEADS_AWAY = re.compile(r"(?:parent|root|\w*target|psparentpath|psdrive)", re.I)
_FULL = re.compile(r"(\$\w+)\.(?:FullName|Path|ProviderPath|PSPath)\b", re.I)
_SET = ("$true", "$false", "$null")
_SETS_FOLDER = re.compile(r"CurrentDirectory(?:=.*)?$|\.(?:Set|Push|Pop)\w*Location$", re.I | re.S)  # [IO.Directory]::SetCurrentDirectory(...)
# Programs that write what they are given somewhere: what lands there differs although the command is the same.
_WRITES = {"cp", "mv", "ln", "link", "install", "ditto", "tee", "tar", "unzip", "sed", "gsed", "copy", "xcopy", "copy-item", "cpi", "move", "move-item",
           "mi", "new-item", "ni", "mklink", "set-content", "sc", "add-content", "ac", "out-file", "tee-object", "expand-archive"}
_DISKS = {"format-volume", "clear-disk", "initialize-disk", "diskpart", "clear-recyclebin"}
_RULED = (_DELETES | _MOVES | _SHELLS | _POWERSHELLS | _EVALS | _CODE | _WRAPPERS | _DISKS
          | {"cmd", "forfiles", "find", "gfind", "fd", "git", "gh", "rsync", "robocopy", "ssh", "osascript", "diskutil", "dd", "security",
             "zip", "tar", "7z"})
# Packing programs that remove what they packed when told to, and how many of the names they get are not such files.
_PACKS = {"zip": (re.compile(r"-[a-zA-Z\d]*m[a-zA-Z\d]*|--move"), 1), "7z": (re.compile(r"-sdel", re.I), 2), "tar": (re.compile(r"--remove-files"), 0)}
# Words without which a command deletes and moves nothing, so that it need not be known what a list like grep -R . | head goes through.
_REMOVES = re.compile(r"(?<![a-z])s?rm|(?<![a-z])mv|\br[di]\b|del|eras|mov|unlink|shred|trash|renam|replace|clean|zip|7z|\$[\w{(]", re.I)
# Options with which a program that lists files goes through links to folders.
_FOLLOWS = {"find": re.compile(r"-[EHLPXdsx]*L[EHLPXdsx]*|-follow"), "gfind": re.compile(r"-L|-follow"), "fd": re.compile(r"-\w*L\w*|--follow"),
            "rg": re.compile(r"-\w*L\w*|--follow"), "grep": re.compile(r"-\w*R\w*|--dereference-recursive")}
# Programs that print names of files, and programs that only pass such names on.
_LISTS = {"find", "gfind", "fd", "ls", "rg", "grep", "echo", "printf", "get-childitem", "gci", "dir", "get-item", "gi", "write-output",
          "resolve-path", "rvpa", "convert-path"}
_FILTERS = {"grep", "egrep", "rg", "sort", "uniq", "head", "tail", "tr", "cut", "awk", "sed", "where-object", "where", "?",
            "select-object", "select", "sort-object", "xargs"}
# Of these: the ones that can write another name than they got, what xargs may start without that, and how sed's script is read.
_WRITERS = {"sed", "awk", "tr", "cut", "xargs"}
_PASSES = {"echo", "printf", "ls", "basename", "dirname", "realpath", "readlink", "grep", "egrep", "rg", "stat"}
_PUTS = re.compile(r"s([^\w\s\\])((?:\\.|(?!\1).)*)\1((?:\\.|(?!\1).)*)\1[gpiI\d]*", re.S)  # s|old|new|
_ONLY_CHOOSES = re.compile(r"(?:[\s\d,;$!{}pdqnP]|/(?:\\.|[^/\\])*/I?)*")
_TO_THE_ROOT = re.compile(r"^\^(?:.*\w|(?:.*[^.])?\\?\.)$", re.S)  # s/^dist// and s/^\.// leave /x
_MAKES_NONE = _CD | _POPS | _DELETES | {"true", "false", ":", "test", "[", "[[", "ls", "pwd", "echo", "printf", "cat", "test-path", "get-location"}
_EACH = {"%", "foreach", "foreach-object"}
_GIT_LISTS = {"ls-files", "diff", "status", "ls-tree"}
_GIT_VALUES = {"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--exec-path", "--super-prefix", "--config-env"}
_VALUES = {"-R", "--repo", "-C", "--prefix", "--registry", "--filter", "-F", "--workspace", "-w", "--dir", "--cwd", "--config"}
_ASKING_DISK = re.compile(r"erase|partition|reformat|zerodisk|randomdisk|delete", re.I)
_CODE_DELETES = re.compile(r"\brmtree\b|\bos\.(?:remove|unlink|rmdir|removedirs)\b|\.(?:unlink|rmdir)\(|\b(?:rm|rmdir|unlink)Sync\b|"
                           r"\b(?:fs\w*|promises)\.(?:rm|rmdir|unlink)\b|\bremove_tree\b|\bremoveSync\b|\bFileUtils\.rm|\b(?:File|Dir)\.(?:delete|unlink)\b|\bunlink\b|\bsend2trash\b")
# The same for a move, of which only the source leaves its place.
_CODE_MOVES = re.compile(r"\bshutil\.move\b|\bos\.(?:renames?|replace)\b|\b(?:rename|move)Sync\b|\b(?:fs\w*|promises)\.(?:rename|move)\b|"
                         r"\bshutil\s+import\b[^\n;]*\bmove\b|\bFileUtils\.(?:mv|move|remove)\w*|"
                         r"\bFile\.rename\b|\bPath\([^()]*\)\.(?:rename|replace)\b|(?<![\w.])rename\b(?=\s*[\"'($])")
_CODE_MOVED = re.compile(r"(?:" + _CODE_MOVES.pattern + r")\s*\(?\s*(?:'([^'\\\n]*)'|\"([^\"\\\n]*)\")\s*,|"
                         r"\bPath\(\s*(?:'([^'\\\n]*)'|\"([^\"\\\n]*)\")\s*\)\.(?:rename|replace)\b")  # and a source that is written out
_CODE_MOVES_EACH = re.compile(r"\.rename\((?!\s*(?:columns|index|axis|mapper|\{))")  # for p in Path('x').glob('*'): p.rename(...)
_CODE_HOME = re.compile(r"expanduser|\bhomedir\b|Path\.home|Dir\.home|\bHOME\b|USERPROFILE")
_CODE_AWAY = re.compile(r"\.parents?\b|\bpardir\b|\bdirname\b|\benviron\b|\bgetenv\b|\bprocess\.env\b|\bENV[\[{]|\x03")  # a place that code works out itself
# A folder that is named by itself and may be a link that leads out: join('link', 'dist'), Path('link'). To delete just that link is fine.
_CODE_LINK = re.compile(r"(?:(?:" + _CODE_DELETES.pattern + r")\(?|\bPath\()\s*(?:'[^'\\\n]*'|\"[^\"\\\n]*\")\s*(?:,|\)(?!\s*/|\.(?!unlink\()))")
_CODE_CHDIR = re.compile(r"\bchdir\b")
_CODE_SETS = re.compile(r"\b([A-Za-z_]\w*(?:\s*,\s*\w+){0,9})\s*=(?![=>])(?=([^\n;]{0,300}))|"  # p = ..., and for p in ...
                        r"\bfor\s*\(?\s*(?:(?:const|let|var)\s)?([\w\s,()\[\]]{1,80}?)\s(?:in|of)\s(?=([^\n;:{]{0,300}))")
_CODE_SHELL = re.compile(r"\bos\.(?:system|popen)\b|\bsubprocess\b|\bexec(?:File)?(?:Sync)?\(|\bexec\s*(?=[\"'])|\bspawn(?:Sync)?\(|\bsystem\b|`")
_LITERAL = re.compile(r"'((?:[^'\\\n]|\\.)*)'|\"((?:[^\"\\\n]|\\.)*)\"")
_TEMPLATE = re.compile(_LITERAL.pattern + r"|`((?:[^`\\]|\\.)*)`", re.S)  # and `...`, which is a text in JavaScript and a command in Ruby, Perl and PHP
_FILLED_LATER = re.compile(r"(?:\$?\{[^{}]*\}|%[sd])+")  # `${dir}/x`, f"{dir}/x", "%s/x"
_NOWHERE = {"/dev/null", "nul", "$null", "/dev/stdout", "/dev/stderr", "1", "2", "-"}

# Never a standing permission, however often approved: what they remove, start, fetch or stop differs from one time to the next.
_EVERY_TIME = (_DELETES | _SHELLS | _POWERSHELLS | _EVALS | _WRAPPERS | _DISKS
               | {"cmd", "forfiles", ".", "source", "&", "osascript", "diskutil", "dd", "security", "curl", "wget", "ssh", "scp", "sftp", "rsync", "robocopy",
                  "nc", "ncat", "telnet", "ftp", "iwr", "irm", "invoke-webrequest", "invoke-restmethod", "start-bitstransfer", "uvx", "pipx",
                  "kill", "pkill", "killall", "taskkill", "tskill", "stop-process", "spps", "crontab", "at", "launchctl", "schtasks",
                  "reg", "fd"})
_RUN_FILES = {"go", "swift", "java", "kotlin", "groovy", "lua", "luajit", "rscript", "julia", "dotnet", "open"}
_SCRIPT = re.compile(r"\.(?:go|swift|jar|java|kts?|groovy|lua|r|jl|csx|command|tool|sh|app)$", re.I)
_GIT_EVERY_TIME = {"clean", "reset", "restore", "rm", "checkout", "filter-branch", "filter-repo", "worktree"}


@dataclass
class Step:
    """One simple command: its words without their quotes, and what is wired to it."""
    words: list[str] = field(default_factory=list)
    link: str = ""  # what joins it to the step before: ; & && || | or a new line; ;; in a case, and { for the body of a function
    texts: list[str] = field(default_factory=list)  # here-documents
    leads: list[str] = field(default_factory=list)  # for each group: the word before it
    files: list[str] = field(default_factory=list)  # where its redirections go
    groups: list[tuple[str, list["Step"]]] = field(default_factory=list)  # ( ... ), and { ... } in PowerShell
    spots: list[tuple[int, bool]] = field(default_factory=list)  # for each group: how many words stand before it, and whether the last one touches it
    literal: bool = False  # begins with a quoted text: PowerShell takes it as a value, not as the name of a program
    then: str = ""         # what joins the next step to this one


class Reader:
    """Splits one command line. ``windows`` reads it as PowerShell and cmd do, otherwise as sh, bash and zsh do."""

    def __init__(self, text: str, windows: bool):
        self.text = text.replace("\r\n", "\n").replace("\r", "\n")
        self.windows, self.at = windows, 0
        self.nested: list[list[Step]] = []
        self.streams: set[str] = set()  # which of them stand in <( ... )
        self.clear = True  # False: it could not be read to the end

    def steps(self, stop: str = "") -> list[Step]:
        text, done, step = self.text, [], Step()
        word: str | None = None
        target: list[str] | None = None
        waiting: list[tuple[bool, str, bool, list[str]]] = []

        def end_word() -> None:
            nonlocal word, target
            if word is not None:
                (step.words if target is None else target).append(word if target is None else word.replace(_QUOTE, ""))
                word = target = None

        def end_step(link: str) -> None:
            nonlocal step, target
            end_word()
            target = None
            if step.words or step.texts or step.files or step.groups or any(step.texts is row[3] for row in waiting):
                done.append(step)
                step = Step(link=link)
            elif not (link == "\n" and step.link in ("|", "&&", "||", ";;", *(() if self.windows else "&"))):  # "a |" goes on after a new line
                step.link = link

        while self.at < len(text):
            char, after = text[self.at], text[self.at + 1:self.at + 2]
            if stop and char == stop:
                self.at += 1
                end_step("")
                return done
            plain = _PLAIN.match(text, self.at)
            if plain:
                word, self.at = (word or "") + plain[0], plain.end()
            elif char == "\n":
                self.at += 1
                end_step("\n")
                for dash, end, literal, texts in waiting:
                    texts.append(self._document(dash, end, literal))
                waiting = []
            elif char.isspace():
                if word == "{" and target is None and (step.groups or step.words[:1] == ["function"]):
                    word = None
                    end_step("{")  # name() { ... }: what follows is a command of its own
                    word = "{"
                end_word()
                self.at += 1
            elif char == "#" and word is None:
                end = text.find("\n", self.at)
                self.at = len(text) if end < 0 else end
            elif char in "'\"" and self.windows and word == "@" and after == "\n":  # a PowerShell here-string
                step.literal = step.literal or not step.words and target is None
                end = text.find("\n" + char + "@", self.at + 1)
                self.clear = self.clear and end >= 0
                word, self.at = text[self.at + 2:end if end >= 0 else len(text)], end + 3 if end >= 0 else len(text)
            elif char == "'":
                step.literal = step.literal or word is None and not step.words and target is None
                word = (word or "") + self._single()
            elif char == '"':
                step.literal = step.literal or word is None and not step.words and target is None
                self.at += 1
                word = (word or "") + self._double('"')
            elif char == "\\" and not self.windows:
                self.at += 2
                if after != "\n":
                    word = (word or "") + after
            elif char in "`^" and self.windows:
                if after == "\n":
                    self.at += 2
                elif after and (char == "`" or after in "&|<>^()"):
                    word, self.at = (word or "") + after, self.at + 2
                else:
                    word, self.at = (word or "") + char, self.at + 1
            elif char in "$(" and not self.windows and _ARITHMETIC.match(text, self.at):
                word, self.at = (word or "") + "0", _ARITHMETIC.match(text, self.at).end()
            elif char == "$" and after == "'" and not self.windows:
                self.at += 1
                word = (word or "") + self._single(ansi=True)
            elif char == "$":
                word = (word or "") + self._dollar()
            elif char == "`":
                self.at += 1
                word = (word or "") + self._hole("`")
            elif char in "<>" or char == "&" and after == ">":
                if not self.windows and text.startswith("<<<", self.at):
                    end_word()
                    self.at, target = self.at + 3, step.texts
                elif not self.windows and text.startswith("<<", self.at):
                    found = _HEREDOC.match(text, self.at)
                    if word is not None and word.isdigit():
                        word = None
                    end_word()
                    self.at = found.end() if found else self.at + 2
                    if found:
                        end = next(part for part in (found[2], found[3], found[5]) if part is not None)
                        waiting.append((bool(found[1]), end, found[5] is None or bool(found[4]), step.texts))
                    else:
                        self.clear = False
                elif not self.windows and after == "(":  # <( ... ) and >( ... )
                    self.at += 2
                    hole = self._hole(")")
                    self.streams |= {hole} if char == "<" else set()
                    word = (word or "") + hole
                else:
                    if word is not None and word.isdigit():  # the 2 in 2>file names a stream
                        word = None
                    end_word()
                    self.at, target = _REDIRECT.match(text, self.at).end(), step.files
            elif char in ";&|":
                found = _JOIN.match(text, self.at)
                self.at = found.end()
                end_step(";;" if found[0][:2] in (";;", ";&") else ";" if found[0][0] == ";" else "|" if found[0] == "|&" else found[0])
            elif char == "(" or char == "{" and self.windows:
                self.at += 1
                touches = word is not None and target is None
                end_word()
                step.spots.append((len(step.words), touches))
                step.groups.append((char, self.steps(")" if char == "(" else "}")))
                step.leads.append(re.sub("^[\u2013-\u2015]", "-", step.words[-1].lower().rstrip(":")) if step.words else "")  # PowerShell takes a long dash too
            elif char == ")" or char == "}" and self.windows:  # one without a start: the pattern of a case branch
                self.at += 1
                end_step(";")
            else:
                word, self.at = (word or "") + char, self.at + 1
        if stop:
            self.clear = False
        end_step("")
        return done

    def _single(self, ansi: bool = False) -> str:
        pattern = r"'((?:[^']|'')*)'" if self.windows else r"'((?:[^'\\]|\\.)*)'" if ansi else r"'([^']*)'"
        found = re.compile(pattern, re.S).match(self.text, self.at)
        if not found:
            self.clear = False
            rest, self.at = self.text[self.at + 1:], len(self.text)
            return rest
        self.at = found.end()
        if ansi:
            try:
                return codecs.decode(found[1].encode("latin-1", "backslashreplace"), "unicode_escape")
            except ValueError:
                return UNKNOWN
        return found[1].replace("''", "'") if self.windows else found[1]

    def _double(self, end: str, quoted: bool = True) -> str:
        """The rest of a double-quoted text up to ``end``; the $( ) and backticks inside it are commands. ``quoted``: False
        for what stands in ${X:-...} outside quotes, and in a here-document."""
        out, text, escape = [], self.text, "`" if self.windows else "\\"
        mark = _QUOTE if quoted and end and not self.windows else ""
        while self.at < len(text):
            char, after = text[self.at], text[self.at + 1:self.at + 2]
            run = _QUOTED.match(text, self.at)
            if run:
                out.append(run[0])
                self.at = run.end()
            elif char == end and not (self.windows and end == '"' and after == '"'):
                self.at += 1
                return "".join(out)
            elif char == end:
                out.append(char)
                self.at += 2
            elif char == escape:
                out.append(after if after in '"\\$`' or self.windows else "" if after == "\n" else char + after)
                self.at += 2
            elif char == "$":
                out.append(mark + self._dollar(bool(mark)))
            elif char == "`":
                self.at += 1
                out.append(mark + self._hole("`"))
            else:
                out.append(char)
                self.at += 1
        if end:
            self.clear = False
        return "".join(out)

    def _dollar(self, quoted: bool = False) -> str:
        if self.text.startswith("$(", self.at):
            self.at += 2
            return self._hole(")")
        if self.text.startswith("${", self.at):
            self.at += 2
            return "${" + self._double("}", quoted) + "}"
        self.at += 1
        return "$"

    def _hole(self, stop: str) -> str:
        steps = self.steps(stop)
        if len(self.nested) >= _MOST_HOLES:
            self.clear = False
            return UNKNOWN
        self.nested.append(steps)
        return chr(_HOLES + len(self.nested) - 1)

    def _document(self, dash: bool, end: str, literal: bool) -> str:
        lines, text = [], self.text
        while self.at < len(text):
            stop = text.find("\n", self.at)
            line = text[self.at:stop if stop >= 0 else len(text)]
            bare = line.lstrip("\t") if dash else line
            if bare.startswith(end) and re.match(r"[)`\"]|$", bare[len(end):]):
                # "EOF)" closes a here-document inside $( ) as well: go on right behind the word.
                self.at += len(line) - len(bare) + len(end)
                break
            lines.append(line)
            self.at = stop + 1 if stop >= 0 else len(text)
        body = "\n".join(lines)
        if literal or not re.search(r"\$\(|`", body):
            return body
        inner = Reader(body, self.windows)
        inner.nested = self.nested
        body = inner._double("")
        self.clear = self.clear and inner.clear
        return body


@dataclass
class Place:
    """Where a command stands: its folder (None: unknown), the way back, and the variables set so far."""
    folder: str | None
    home: str
    env: dict[str, list[str]] = field(default_factory=dict)  # a list of PowerShell is one word with commas: dist,D:\\x
    back: list[str | None] = field(default_factory=list)
    cmd: bool = False  # read by cmd rather than PowerShell
    lists: set[str] = field(default_factory=set)  # PowerShell variables that hold a list: += adds to it, and else to the text
    branches: int = 0  # inside so many if, loop or script blocks: what is set there may or may not have been
    fetched: set[str] = field(default_factory=set)  # variables that hold a text from somewhere else: S=$(curl ...)
    blocks: list[list] = field(default_factory=list)  # sh, for each open if, loop, case, { or function: [its word, the folder before it, where its branches ended]

    def copy(self) -> "Place":
        return Place(self.folder, self.home, dict(self.env), list(self.back), self.cmd, set(self.lists), self.branches, set(self.fetched))

    def put(self, name: str, new: list[str], maybe: bool = False) -> None:
        """Set a variable. After "if ...; then d=/x; else d=dist; fi" it can be both."""
        old = self.env.get(name, []) if maybe or self.branches else []
        self.env[name] = list(dict.fromkeys([*old, *new])) if len(old) + len(new) <= 64 else [UNKNOWN]


@dataclass
class Reading:
    clear: bool = True              # False: it could not be read to the end
    hidden: bool = False            # what it starts cannot be seen: $X -rf ~/Documents, an encoded command that does not decode
    deletes_outside: bool = False
    sends: bool = False
    pushes: list[tuple[str | None, str]] = field(default_factory=list)  # (folder, the words after "git push")
    said: list[str] = field(default_factory=list)     # each simple command in plain spelling, without the program's options
    touches: list[str] = field(default_factory=list)  # words that may name a file, resolved after a cd


def _as_sh(reader: Reader, path: str | None) -> str | None:
    """A folder of this computer as sh holds it: Git Bash writes HOME and PWD with / on Windows. A value is read again (eval,
    bash -c), and there sh takes each \\ for an escape, so C:\\Users\\x would come out as a name inside the project."""
    return path if not path or reader.windows or os.sep != "\\" else path.replace("\\", "/")


def _native(path: str) -> str:
    """Git Bash on Windows writes C:\\Users as /c/Users."""
    return path[1] + ":" + (path[2:] or "/") if os.sep == "\\" and re.match(r"/[A-Za-z](?:/|$)", path) else path


def _whole(path: str) -> bool:
    """Whether a path says by itself where it is. On Windows \\x hangs on the current drive and D:x on that drive's folder."""
    return os.path.isabs(path) and (os.sep == "/" or bool(os.path.splitdrive(path)[0]))


def _same_drive(path: str, folder: str) -> bool:
    """Whether a path that is not whole can be followed from this folder: it names no other drive."""
    drive, here = os.path.splitdrive(path)[0].lower(), os.path.splitdrive(folder)[0].lower()
    return os.sep == "/" or drive in ("", here) and (path[0] not in "\\/" or bool(here))


def _is_link(row: os.DirEntry) -> bool:
    return row.is_symlink() or getattr(row, "is_junction", bool)()


def _as_path(literal: str) -> str:
    """A text in code as the path it may be, seen from the working folder; "" when it is none. What is filled in while the
    code runs (`${dir}/../x`) counts as one folder below that."""
    if not re.search(r"[\\/]|^~|^\.\.$", literal) or re.match(r"\\(?!\\)|\x03|[A-Za-z]:(?![\\/])", literal):  # '\n', 'w:gz'
        return ""
    return _FILLED_LATER.sub("x", re.sub(r"(?<![^\\/])" + _FILLED_LATER.pattern + r"(?![^\\/])", ".", literal))


def _handed(text: str, found: re.Match, first: bool) -> str:
    """What a call in code works on: what stands in its brackets, or before .unlink(). ``first``: only the first of them."""
    at, depth, most = found.start(), 0, 2000
    if found[0].startswith("Path("):
        return found[0]
    if found[0][0] == ".":
        while at > found.start() - most and at and (depth or text[at - 1] in ")]}_.$" or text[at - 1].isalnum()):
            at -= 1
            depth += (text[at] in ")]}") - (text[at] in "([{")
        return text[at:found.start()]
    at = re.compile(r"\w*\s*").match(text, found.end()).end()
    bracket = text[at:at + 1] == "("
    at = start = at + bracket
    while at < min(len(text), start + most) and (depth or not (text[at] in ")]}" or not bracket and text[at] in ";\n" or first and text[at] == ",")):
        depth += (text[at] in "([{") - (text[at] in ")]}")
        at += 1
    return text[start:at]


def _finds_its_way(text: str, kept: str, moves: list[re.Pattern]) -> bool:
    """Whether code deletes, or moves away, something whose place it works out itself: a folder above one it knows, or a
    variable of the computer. ``kept``: the text without the moves that are known to be fine."""
    if not _CODE_AWAY.search(text) or len(text) > 50_000:
        return bool(_CODE_AWAY.search(text))
    text, kept = (re.sub(r"(?<=[(\[{,])\s*\n\s*", " ", one) for one in (text, kept))
    away: set[str] = set()

    def leads(part: str) -> bool:
        return bool(_CODE_AWAY.search(part)) or not away.isdisjoint(re.findall(r"\w+", part))
    for _ in range(5):  # a = os.environ['X']; b = a + '/y'; rmtree(b)
        more = {name for found in _CODE_SETS.finditer(text) if leads(found[2] or found[4] or "") for name in re.findall(r"\w+", found[1] or found[3])}
        if more <= away:
            break
        away |= more
    return any(leads(_handed(one, found, one is kept)) for one, patterns in ((text, [_CODE_DELETES, _CODE_CHDIR]), (kept, moves))
               for pattern in patterns for found in pattern.finditer(one))


def _unglued(words: list[str], place: Place) -> list[str]:
    """cd.. and rd/s/q as a command and its words, and @rd without the @ that only keeps cmd quiet."""
    word = words[0].lstrip("@") if place.cmd and words[0] != "@" else words[0]
    found = _GLUED.fullmatch(word)
    if found and (place.cmd or found[2] and found[2][0] != "/"):  # PowerShell knows cd.. and cd\\, not cd/d
        return [found[1], found[2], *words[1:]] if found[1] else [found[3], *re.findall(r"/[^/]+", found[4]), *filter(None, [found[5]]), *words[1:]]
    return [word, *words[1:]]


class _TooMuch(Exception):
    """The command asks for more reading than any real one: a=$a$a;a=$a$a;... doubles with every step."""


class _TooMany(_TooMuch):
    """More names in the project's folders than are looked at for one command."""


_BLOCKS = {"dynamicparam": 0, "begin": 1, "process": 2, "end": 3, "clean": 4}  # of PowerShell, in the order they run


class _Judge:
    def __init__(self, project: str, start: str):
        self.project, self.start, self.found, self.depth = project, start, Reading(), 0
        self.root = os.path.realpath(project) if project else ""
        self.work, self.known, self.given = 0, {}, {}
        self.made = False  # whether something before may have made a new folder
        self.removes = True  # whether a word in the command may delete or move something
        self.looked, self.listed, self.links = 0, {}, []  # names listed so far, by folder, and links to places outside that this command makes itself

    def spend(self, amount: int = 1) -> None:
        self.work += amount
        if self.work > _MOST_WORK:
            raise _TooMuch

    def entries(self, folder: str) -> list[os.DirEntry]:
        """What really lies in a folder. A delete that would need too many of them is not read to the end."""
        if folder in self.listed:
            return self.listed[folder]
        rows = []
        try:
            with scandir(folder) as listed:
                for row in listed:
                    self.looked += 1
                    if self.looked > _MOST_ENTRIES:
                        raise _TooMany
                    rows.append(row)
        except OSError:
            pass  # not there, or not ours to read
        self.listed[folder] = rows
        return rows

    # -- reading a text and its steps

    def text(self, command: str, place: Place, windows: bool) -> None:
        self.depth += 1
        try:
            if self.depth > 12:
                self.found.clear = False
                return
            command = command.replace(_QUOTE, "")  # another shell reads it, with its own quotes
            reader = Reader(command if windows else _SPACE.sub(" ", command), windows)
            steps = reader.steps()
            self.found.clear = self.found.clear and reader.clear
            self.run(reader, steps, place, [])
        finally:
            self.depth -= 1

    def in_turn(self, steps: list[Step]) -> list[Step]:
        """The begin, process and end blocks of a PowerShell function or script block in the order they run, which need not be
        the order they are written."""
        named = [bool(step.groups) and len(step.words) == len(step.groups) and all(word.lower() in _BLOCKS for word in step.words) for step in steps]
        turns = [_BLOCKS[word.lower()] for step, blocks in zip(steps, named) if blocks for word in step.words]
        if turns == sorted(turns):
            return steps
        blocks = [replace(step, words=[word], link=";", groups=[group], leads=[word.lower()]) for step, own in zip(steps, named) if own
                  for word, group in zip(step.words, step.groups)]
        return [step for step, own in zip(steps, named) if not own] + sorted(blocks, key=lambda step: _BLOCKS[step.words[0].lower()])

    def run(self, reader: Reader, steps: list[Step], place: Place, fed: list[Step]) -> None:
        if reader.windows and not place.cmd:
            steps = self.in_turn(steps)
        line, first = list(fed), Step()
        certain, doubtful, began = [], [], place.folder  # the folders before each cd of this a && b || c, by whether that cd surely happens
        for step, after in zip(steps, [*steps[1:], Step()]):
            step.then = after.link
            if step.link != "|":
                line = list(fed)
            if step.link not in ("&&", "||", "|"):
                self.perhaps(place, *doubtful)
                certain, doubtful, began = [], [], place.folder
            before = place.folder
            if step.link == "||":  # it runs when something before it failed
                self.perhaps(place, *certain, *doubtful)
            started = place.folder
            self.step(reader, step, place, line)
            if place.folder != started and self.missing(place.folder, started, place):  # cd nope; cd ..; rm -rf app2
                place.folder = started
            if place.folder == started and step.link == "||":
                place.folder = before
            elif place.folder != started:
                sure = step.link not in ("&&", "||") and self.there(place.folder, started, place)
                seen = certain if sure else doubtful
                seen += [started] if started not in seen else []
                if len(seen) > 64:
                    raise _TooMuch
                if step.link == "||" or step.link == "|" and not reader.windows:  # zsh stays where the last one of a pipe went, bash does not
                    self.perhaps(place, before, started)
            if not reader.windows and step.then in ("|", "&"):  # what runs beside the rest does not move it
                if step.words[:1] not in _ENDS:
                    place.folder = before
                if step.then == "&":  # of a && b & zsh keeps a in the shell itself, sh and bash do not
                    self.perhaps(place, began)
            if step.link != "|":
                first = step
            elif reader.windows and not place.cmd:  # $d = Get-Item x | Sort-Object: what comes out of the pipe
                for name, _ in (self.target(first.words) or ((), "", ()))[0]:
                    place.env[name] = [self.feed(reader, [*line, step], place)]
            line.append(step)
        self.perhaps(place, *doubtful)

    def step(self, reader: Reader, step: Step, place: Place, line: list[Step]) -> None:
        for word in (*step.words, *step.texts, *step.files):
            for hole in _HOLE.findall(word):
                self.brackets(reader, self.nested(reader, hole), place, place.copy(), [])
        words, self.given = list(step.words), {}
        before = place.env.get(words[-1].rstrip("+="), []) if words else []
        item = self.feed(reader, line, place) if line else ""
        if reader.windows and not place.cmd and step.groups:
            if self.calls(reader, step, place):
                self.found.deletes_outside = True
        if step.link == ";;" and place.blocks and place.blocks[-1][0] == "case":  # the next branch starts where the first one did
            place.blocks[-1][3].append(place.folder)
            place.folder = place.blocks[-1][1]
        while words and (words[0].lower() in _KEYWORDS or words[0] == "-p" and step.words[0] == "time"):
            word = words.pop(0)
            if not reader.windows:
                place.branches = max(0, place.branches + (word in ("if", "do")) - (word in ("fi", "done", "esac")))
                self.block(word, step, place)
        if not reader.windows and words[:1] == ["case"]:
            place.branches += 1
            self.block("case", step, place)
        if len(words) > 2 and words[0] in ("for", "select") and words[2] == "in" and not place.cmd:
            place.env[words[1]] = [value for word in self.both(reader, words[3:], place) for value in self.values(reader, word, place)]
            words = []
        elif place.cmd and len(words) > 1 and words[0].lower().lstrip("@") == "for":
            self.counts(reader, words, step, place)
            words = []
        elif words and words[0] in ("case", "function"):
            words = []
        if reader.windows and not place.cmd:
            self.adds(reader, step, place)
        words = self.assign(reader, words, place, step.groups, step.link in ("&&", "||"), step)
        self.keeps(reader, step, place)
        if not reader.windows and not words and step.groups and step.words and step.words[-1].endswith("="):  # LIST=(a b)
            listed = [word for _, group in step.groups for part in group for word in part.words]
            name, more = step.words[-1].rstrip("+="), step.words[-1].endswith("+=")
            place.put(name, [*(before if more else []), *(value for word in self.both(reader, listed, place) for value in self.values(reader, word, place))])
        if words:
            self.program(reader, words, step, place, line, item)
            self.made = self.made or self.name(reader, words[0], place) not in _MAKES_NONE
        if reader.windows and place.cmd and step.words and re.fullmatch(r"@?(?:if|for|else)", step.words[0], re.I):
            self.conditional(reader, step.words, step, place, line, item)
        if words and words[0].lower() == "foreach" and step.groups and step.groups[0][1]:  # foreach ($f in 'a','b') { ... }
            (head, *more), listed = step.groups[0][1], []
            if not more and len(head.words) > 1 and head.words[1].lower() == "in":
                listed = (head.words[2:] if head.words[2:] and self.name(reader, head.words[2], place) in _LISTS and not head.groups
                          else [self.worth(reader, head.words[2:], head, place)])
            place.env[(head.words or [""])[0].lstrip("$").lower()] = [part for word in listed for value in self.values(reader, word, place)
                                                                      for part in value.split(",") if part] or [UNKNOWN]
        kept = re.match(r"\$\w+=(?=[A-Za-z])", "".join(step.words)) if reader.windows and not words else None
        starts = [step.words[-1].rpartition("=")[2]] if kept else words  # $job = Start-Job { ... }
        if reader.windows and words and self.name(reader, words[0], place) in ("%", "foreach", "foreach-object"):
            # PowerShell runs the -Begin block first and the -End block last, wherever they are written.
            turns = [0 if re.fullmatch("-b(e(g(in?)?)?)?", lead) else 2 if re.fullmatch("-end?", lead) else 1 for lead in step.leads]
            step = replace(step, groups=[group for _, group in sorted(zip(turns, step.groups), key=lambda row: row[0])])
        start = self.begins(reader, _unglued(starts, place), step, place) if starts and step.groups and reader.windows else place
        items = self.items(reader, step, line, place, item)
        each = {"_": items or [item]} if item and (step.link == "|" or "_" not in place.env) else {}  # in an if, $_ stays what it was
        for shape, group in step.groups:
            if start is not place:
                self.run(reader, group, place.copy(), line)
            if shape == "{" and reader.windows and step.words and step.words[-1][-1:] == "@" and _LIST.fullmatch(step.words[-1]):  # @{Path='x'} sets no $path
                self.run(reader, group, start.copy(), line)
            elif shape == "{":
                before = start.folder
                start.env.update(each)
                start.branches += 1
                kept = dict(start.env) if items else {}
                self.run(reader, group, start, line)
                if kept:  # the next name comes where this one left the folder and the variables
                    start.env.update({key: [UNKNOWN] for key, values in kept.items() if start.env.get(key) != values}, _=items)
                    start.folder = start.folder if start.folder == before else None
                    self.run(reader, group, start, line)
                start.branches -= 1
                if reader.windows and (step.words[-1:] != ["finally"] or "catch" in step.words):
                    self.perhaps(start, before)
            else:
                inside = start.copy()
                inside.env.update(each)
                self.brackets(reader, group, start, inside, line)

    def items(self, reader: Reader, step: Step, line: list[Step], place: Place, item: str) -> list[str]:
        """'dist','build' | ForEach-Object { ... }: the names that $_ stands for in it. [] when they are not written out."""
        if not reader.windows or place.cmd or item != OWN or step.link != "|" or not step.words or self.name(reader, step.words[0], place) not in _EACH:
            return []
        value = self.shown(reader, line[0], line[0].words, place)
        items = [part for one in self.values(reader, value, place) for part in one.split(",") if part] if value else []
        return items if not any(part[0] in OWN + UNKNOWN for part in items) else []

    def brackets(self, reader: Reader, steps: list[Step], place: Place, inside: Place, line: list[Step]) -> None:
        """( ... ) and $( ... ). sh comes back from a cd in them; PowerShell and cmd do not."""
        before = inside.folder
        self.run(reader, steps, inside, line)
        if reader.windows and os.sep == "\\" and inside.folder != before:
            place.folder = None
        if reader.windows and not place.cmd:  # if (($d = 'D:\\x')) sets $d outside the brackets too
            for name in place.env.keys() - {"_"}:
                if inside.env.get(name, [UNKNOWN]) != place.env[name]:
                    place.put(name, inside.env.get(name, [UNKNOWN]), True)

    def perhaps(self, place: Place, *others: str | None) -> None:
        """After a cd that may not have happened: of the folders the command may stand in, go on from the one that is outside the
        project. With two of them it is not known where a later cd leads."""
        for other in others:
            if place.folder != other and self.outside(".", Place(other, place.home)):
                place.folder = None if self.outside(".", place) else other

    def there(self, folder: str | None, before: str | None, place: Place) -> bool:
        """Whether a cd to this folder can be counted on. Asked only on the way back into the project, where a cd that fails matters."""
        if folder is None or folder[0] == OWN or folder == self.start or not self.outside(".", Place(before, place.home)):
            return True
        return self.outside(".", place) or os.path.normcase(os.path.realpath(folder)) == os.path.normcase(self.root) or os.path.isdir(folder)

    def missing(self, folder: str | None, before: str | None, place: Place) -> bool:
        """Whether a cd within the project fails for certain: its folder is not there, and nothing before it can have made it."""
        return bool(folder and before and not self.made and OWN not in folder + before and not re.search(r"[*?\[]", folder)
                    and not self.outside(folder, place) and not self.outside(before, place)
                    and os.path.isdir(before) and not os.path.exists(folder))

    def block(self, word: str, step: Step, place: Place) -> None:
        """sh: follow the folder through the branches of if, loops, case, { } and functions, each of which may be left out."""
        blocks, top = place.blocks, place.blocks[-1] if place.blocks else ["", None, None, []]
        if word in ("if", "do", "case", "{"):
            left_out = word != "{" or step.link in ("&&", "||", "|", "{")
            blocks.append([word if left_out else "", place.folder, place.folder, []])
        elif word == "then" and top[0] == "if":
            top[2] = place.folder  # where the condition leaves it
        elif word in ("elif", "else") and top[0] == "if":
            top[3].append(place.folder)
            before, place.folder = top[1], top[2]
            self.perhaps(place, before)  # the cd that was the condition failed
            top[0], top[1] = "if" if word == "elif" else word, place.folder
        elif word in ("fi", "done", "esac", "}") and blocks:
            kind, before, after, ends = blocks.pop()
            self.perhaps(place, *ends, *([after] if kind == "if" else [before] if kind in ("do", "case", "{") or step.then in ("|", "&") else []))

    def conditional(self, reader: Reader, words: list[str], step: Step, place: Place, line: list[Step], item: str) -> None:
        """cmd: if exist x cd /d D:\\, for %i in (...) do rd x. The command stands behind the condition."""
        seen = 0
        for at in range(1, len(words)):
            rest = _unglued(words[at:], place)
            if _DRIVE.fullmatch(rest[0]) or self.name(reader, rest[0], place) in _RULED | _CD | _POPS:
                before = place.folder
                own = [row for row in zip(step.spots, step.groups, step.leads) if row[0][0] > at]  # not the (...) of the for
                spots, groups, leads = map(list, zip(*own)) if own else ([], [], [])
                self.program(reader, rest, replace(step, spots=spots, groups=groups, leads=leads), place, line, item)
                self.perhaps(place, before)
                seen += 1
                if seen > 3:
                    return

    def counts(self, reader: Reader, words: list[str], step: Step, place: Place) -> None:
        """cmd: for %i in (dist build) do ...: what %i stands for. With /f and /r only the running command knows."""
        for at, word in enumerate(words):
            if word.lower().lstrip("@") != "for":
                continue
            found = _LOOPED.fullmatch("".join(words[at + 1 + (words[at + 1:at + 2] in (["/d"], ["/D"])):][:1]))
            group = next((group for (spot, _), (_, group) in zip(step.spots, step.groups) if spot > at), [])
            if found:
                listed = [part for one in group for word in one.words for part in word.split(",") if part]
                known = listed and not any(one.groups or one.link == "|" for one in group)
                old = place.env.get("%" + found[1], []) if at else []
                place.env["%" + found[1]] = [*old, *(value for word in listed for value in self.values(reader, word, place))] if known else [UNKNOWN]

    def begins(self, reader: Reader, words: list[str], step: Step, place: Place) -> Place:
        """Where the program that this one starts begins: Start-Process -WorkingDirectory D:\\x cmd ..., env -C /x rm ..."""
        name, args = self.name(reader, words[0], place), words[1:]
        inside = place
        if name in _JOBS or name in ("invoke-command", "icm") and any(map(_ELSEWHERE.fullmatch, args)) or (
                name == "wsl" and args[:1] == ["~"]):
            inside = place.copy()
            inside.folder = None
        elif name in _WRAPPERS | _RUNNERS | _POWERSHELLS or name == "forfiles":
            for at, word in enumerate(args):
                found = _STARTS_IN.fullmatch(word) or name in _STARTS_IN_OF and _STARTS_IN_OF[name].fullmatch(word)
                if found:
                    inside, given = place.copy(), found[1] or "".join(args[at + 1:at + 2])
                    if reader.windows and any(shape == "(" for shape, _ in step.groups):  # -WorkingDirectory (Join-Path ...)
                        given = UNKNOWN
                    self.move(reader, ["cd", given.rstrip(",") or UNKNOWN], inside, False)
                    self.perhaps(inside, place.folder)
                    break
        return inside

    def nested(self, reader: Reader, hole: str) -> list[Step]:
        at = ord(hole) - _HOLES
        return reader.nested[at] if at < len(reader.nested) else []

    def target(self, words: list[str]) -> tuple[list[tuple[str, str]], str, list[str]] | None:
        """PowerShell's $d = ..., $d += ..., $a, $b = ...: the variables with the part of them that is set, the sign, and what follows."""
        at = next((at for at, word in enumerate(words[:8]) if "=" in word), None)
        if at is None or words[0][:1] not in ("$", "["):
            return None
        head, _, rest = words[at].partition("=")
        head, sign = re.fullmatch(r"(.*?)(\?\?|[-+*/%])?", "".join([*words[:at], head]), re.S).groups()
        names = [_TARGET.fullmatch(part) for part in head.split(",")]
        return ([(found[1].lower(), found[2] or "") for found in names], sign or "",
                [word for word in (rest, *words[at + 1:]) if word]) if all(names) else None

    def told(self, reader: Reader, words: list[str], groups: list[tuple[str, list[Step]]]) -> tuple[str, bool]:
        """The value PowerShell reads in words and brackets, and whether it is a list: 'a', 'b' and @('a'; 'b') are both a,b.
        UNKNOWN for all that has to be worked out first: a command, a sum, a method."""
        head = "".join(words)
        if not groups:
            plain = head and head[-1] != "," and all(one.endswith(",") or two.startswith(",") for one, two in zip(words, words[1:]))
            if not plain or _WORKED.search(head) or any(_GIVES.fullmatch(part) for part in head.split(",")):
                return UNKNOWN, False
            casts = _CASTS.match(head)
            return head[casts.end():] if casts and casts.end() < len(head) else head, "," in head
        shape, steps = groups[0]
        if len(groups) == 1 and not steps and _OWN_FILE.fullmatch(head):
            return _TEMP, False
        if head.lower().endswith("]::new") and len(groups) == 1 and not steps:
            return "", True
        if len(groups) > 1 or not _LIST.fullmatch(head) or any(step.link == "|" for step in steps) or shape == "{" and head[-1:] != "@":
            return UNKNOWN, False
        parts = []
        for step in steps:
            inner = list(step.words)
            if shape == "(" and inner and not step.literal and not re.match(r"[$\[@,\d]", inner[0]) and not (step.groups and step.spots[0][0] == 0):
                return UNKNOWN, False  # (myfunction): a program, not a text
            if shape == "{":  # @{Path = 'x'; Recurse = $true}
                at = next((at for at, word in enumerate(inner) if "=" in word), len(inner))
                inner = [word for word in ("".join(inner[at:at + 1]).partition("=")[2], *inner[at + 1:]) if word]
            elif inner and not step.groups:
                inner[-1] = inner[-1].rstrip(",")  # the list goes on in the next line
            value = self.told(reader, inner, step.groups)[0]
            if value.lower() not in ("$true", "$false", "$null"):
                parts.append(value)
        return ",".join(parts), head[-1:] == "@" or len(parts) > 1 or "," in "".join(parts)

    def worth(self, reader: Reader, words: list[str], step: Step, place: Place) -> str:
        """The value of these last words of a step, as gives() says it: 'a', 'b' or (gci x).FullName or @(gci x)."""
        value = self.told(reader, words, step.groups)[0]
        if value == UNKNOWN and step.groups:
            filled = self.filled(reader, words, step, place)
            value = filled[0] if len(filled) == 1 else UNKNOWN
        return value

    def gives(self, reader: Reader, steps: list[Step], place: Place) -> str:
        """What stands for ( ... ) in PowerShell: names as one text with commas, OWN for files of the project, or UNKNOWN."""
        key = (id(steps), place.folder)  # kept for this one step: brackets in brackets would double the work each time
        if key not in self.given:
            self.given[key] = self.brackets_give(reader, steps, place)
        return self.given[key]

    def brackets_give(self, reader: Reader, steps: list[Step], place: Place) -> str:
        value = self.told(reader, ["@"], [("(", steps)])[0]
        if value != UNKNOWN or not steps or any(step.link not in ("", "|") for step in steps):
            return value
        words = steps[0].words
        if len(steps) == 1 and words and words[0].lower() in ("get-location", "gl", "pwd") and not words[1:]:
            return place.folder or UNKNOWN
        if len(steps) == 1 and (words[:1] or [""])[0].lower() == "join-path":
            return self.joins(reader, self.filled(reader, words, steps[0], place), place)
        value = self.worth(reader, words, steps[0], place) if len(steps) == 1 and steps[0].groups else UNKNOWN  # ((gci x).FullName)
        if value != UNKNOWN:
            return value
        return self.feed(reader, steps, place)

    def joins(self, reader: Reader, words: list[str], place: Place) -> str:
        """Join-Path a b is a/b."""
        parts, named, at = [], {}, 1
        while at < len(words):
            name = re.fullmatch(r"-(path|childpath)|-resolve", words[at], re.I)
            if name and name[1]:
                named[name[1].lower()], at = "".join(words[at + 1:at + 2]), at + 1
            elif words[at].startswith("-"):
                return UNKNOWN
            elif not name:
                parts.append(words[at])
            at += 1
        parts = [*([named["path"]] if "path" in named else parts[:1]), *([named["childpath"]] if "childpath" in named else []),
                 *(parts if "path" in named else parts[1:])]
        if len(parts) < 2 or not all(parts) or re.search(r"(?i)\b(?:function|filter|alias|[sn]al)\b", reader.text):  # function Join-Path { '..' }
            return UNKNOWN
        return UNKNOWN if any(UNKNOWN in value for part in parts for value in self.values(reader, part, place)) else "/".join(parts)

    def filled(self, reader: Reader, args: list[str], step: Step, place: Place) -> list[str]:
        """The last words of a step, each ( ... ) between them read as the value it gives: Remove-Item (Join-Path $PWD dist) -Recurse."""
        rows = [(spot, touches, group) for (spot, touches), (shape, group) in zip(step.spots, step.groups) if shape == "("]
        first, out = len(step.words) - len(args), []
        if not rows:
            return args
        if first < 0 or step.words[first + 1:] != args[1:] or args and not step.words[first].endswith(args[0]):  # another program changed the words
            return [*args, *(UNKNOWN if args[:1] and args[0].lower() == "join-path" else self.gives(reader, group, place) for _, _, group in rows)]
        self.spend()
        value = called = False  # whether the last one of out comes from brackets, and whether the next ( ... ) belongs to its method
        for at in range(first, len(step.words) + 1):
            for spot, touches, group in rows:
                if spot != at or called:
                    called = called and spot != at
                    continue
                given, head, value = self.gives(reader, group, place), out.pop() if touches and at > first else "", True
                kept = re.fullmatch(r"(\$[\w.\[\]]+)\.(?:tostring|trim\w*)", head, re.I)
                if re.fullmatch(r"-\w+[:=]", head):
                    given = head + given
                elif re.fullmatch(r".*\bIO\.Path\]::Combine", head, re.I):
                    given = given.replace(",", "/")
                elif kept:  # $f.ToString()
                    given = kept[1]
                elif head and not _LIST.fullmatch(head) and not re.fullmatch(r".*\bIO\.Path\]::GetFullPath", head, re.I):
                    given = UNKNOWN
                out.append(given)
            if at < len(step.words):
                word = args[at - first]
                if value and re.match(r"\.\w|\[", word):  # (gci x).FullName, (...)[0], (...).Replace('a','b')
                    out[-1] = out[-1] if _SAME.fullmatch(word) else UNKNOWN
                    called = any(spot == at + 1 and touches for spot, touches, _ in rows)
                else:
                    out.append(word)
                    value = False
        return out

    def calls(self, reader: Reader, step: Step, place: Place) -> bool:
        """Whether a method in this step removes or moves away something outside the project (see _CALL)."""
        for at, ((spot, touches), (shape, group)) in enumerate(zip(step.spots, step.groups)):
            found = _CALL.search(step.words[spot - 1]) if touches and spot and shape == "(" else None
            if not found:
                continue
            what, named = [], found[4] or ""
            head = step.words[spot - 1][:found.start()]
            if found[1] == "." and named.lower() == "move" and spot > 1 and re.search(r"\.get(?:file|folder)$", step.words[spot - 2], re.I):
                named, what = "", self.bracket_words(step.groups[:at])  # $fso.GetFile('x').Move('y')
            if named and (found[1] == "::" or named.lower() != "move") or found[1] == "::" and found[2]:
                what = self.first(reader, group[0], place) if group else []
            elif found[2] or found[3] and any(_CALLED.fullmatch(word.split(",")[0]) for part in group for word in part.words):
                owner = _OWNER.search(head.rpartition("=")[2])
                near = step.words[spot - 2] if spot > 1 and not found.start() else ""  # $_ .Delete()
                what = ([owner[1]] if owner else [near] if near[:1] == "$" else
                        [UNKNOWN] if head[:1] == "." and not _SAME.fullmatch(head) else  # (gi x).Parent.Delete(), else (gci x).Delete()
                        [word for word in self.bracket_words(step.groups[:at]) if not word.startswith("-")])
            if self.any_outside(reader, what, place):
                return True
        return False

    def first(self, reader: Reader, step: Step, place: Place) -> list[str]:
        """The first argument of a method: 'a' + 'b', $true is the words a, + and b."""
        at = next((at for at, word in enumerate(step.words) if "," in word), len(step.words))
        words = [*step.words[:at], *filter(None, [word.partition(",")[0] for word in step.words[at:at + 1]])]
        kept = [(spot, group) for spot, group in zip(step.spots, step.groups) if spot[0] <= at]
        return self.filled(reader, words, Step(words, spots=[spot for spot, _ in kept], groups=[group for _, group in kept]), place)

    def joined(self, old: list[str], sign: str, new: list[str]) -> list[str]:
        """What += makes of values that are already there."""
        return [one + sign + two for one in old for two in new] if len(old) * len(new) <= 64 else [UNKNOWN]

    def set(self, reader: Reader, words: list[str], place: Place, groups: list[tuple[str, list[Step]]], maybe: bool = False,
            step: Step | None = None) -> list[str] | None:
        """Remember what PowerShell puts in a variable. Gives the command it comes from, or None when nothing is set here."""
        aim = self.target(words)
        if aim is None:
            return None
        names, sign, rest = aim
        chained = self.target(rest)
        if chained:  # $a = $b = 'x'
            left, (value, many) = self.set(reader, rest, place, groups, maybe, step), ("$" + chained[0][0][0], False)
        else:
            value, many = self.told(reader, rest, groups)
            left = rest if value == UNKNOWN and not _LIST.fullmatch("".join(rest)) else []
            if value == UNKNOWN and groups and step:  # @(gci *.log): names of the project's own files
                value = (self.joins(reader, self.filled(reader, rest, step, place), place) if rest and rest[0].lower() == "join-path"
                         else self.worth(reader, rest, step, place))
                many = value == OWN or "," in value
            elif value == UNKNOWN and rest and rest[0].lower() == "join-path":
                value = self.joins(reader, rest, place)
            elif value == UNKNOWN and rest and not groups:
                value = self.feed(reader, [Step(words=list(rest))], place)  # $f = gci dist
                many = value == OWN
        many = many or value[:1] == "$" and value[1:].lower() in place.lists
        asked = rest if not groups else groups[0][1][0].words if len(groups) == len(groups[0][1]) == 1 and "".join(rest).lower() == ".path" else []
        here = len(asked) == 1 and asked[0].lower() in ("get-location", "gl", "pwd")  # $d = Get-Location, $d = (pwd).Path
        new = [place.folder or UNKNOWN] if here else self.values(reader, value, place)
        for name, member in names:
            old = place.env.get(name, [UNKNOWN])
            listed = name in place.lists
            if member:  # $d[0] = 'x', $p.Path = 'x': one of several
                place.env[name], many = self.joined(old, ",", new), True
            elif sign == "+":
                place.env[name], many = self.joined(old, "," if many or listed else "", new), many or listed
            else:
                place.put(name, [*old, *new] if sign == "??" else [UNKNOWN] if sign else new, maybe)
                many = many or listed and (maybe or place.branches > 0)
            (place.lists.add if many else place.lists.discard)(name)
        return left

    def adds(self, reader: Reader, step: Step, place: Place) -> None:
        """$d.Add('x') puts one more in the list."""
        for word in step.words if step.groups else ():
            found = _ADDS.search(word)
            if found and found.end() == len(word):
                name = found[1].lower()
                new = self.values(reader, self.told(reader, ["@"], step.groups)[0], place)
                place.env[name] = self.joined(place.env.get(name, [UNKNOWN]), ",", new)
                place.lists.add(name)

    def forget(self, name: str, args: list[str], place: Place) -> None:
        """A variable that a command sets by its name (Set-Variable d ..., Get-Item x -OutVariable d) is not known any more."""
        for at, word in enumerate(args):
            found = _NAMES_ONE.fullmatch(word)
            given = [re.sub(r"^-n\w*:", "", word, flags=re.I)] if name in _VARIABLES else [found[1] or "".join(args[at + 1:at + 2])] if found else []
            for one in given:
                place.env.pop(re.sub(r"^\+|^variable:[\\/]?", "", one, flags=re.I).lower(), None)

    def assign(self, reader: Reader, words: list[str], place: Place, groups: list[tuple[str, list[Step]]] = [],
               maybe: bool = False, step: Step | None = None) -> list[str]:
        """Remember NAME=value in front of a command or by itself; the rest is the command."""
        by_name = words[:1] == ["set"] and reader.windows and not place.cmd and "=" not in "".join(words[1:2])  # Set-Variable d 'x'
        if words and words[0] in ("export", "local", "declare", "typeset", "readonly", "set") and not by_name:
            rest = [word for word in words[1:] if not word.startswith("-")]
            self.assign(reader, rest, place, maybe=maybe)
            return []
        if reader.windows and not place.cmd:
            left = self.set(reader, words, place, groups, maybe, step)
            if left is not None:
                return left
        pattern = _ASSIGN_WINDOWS if reader.windows else _ASSIGN
        while words and pattern.match(words[0]):
            found = pattern.match(words[0])
            name, new = found[1].lower() if reader.windows else found[1], self.values(reader, words[0][found.end():], place)
            if not reader.windows and name in place.env and (found[2] or found[3]):  # d[1]=x, d+=x
                new = [*place.env[name], *new] if found[2] else self.joined(place.env[name], "", new)
            place.put(name, new, maybe)
            words = words[1:]
        return words

    # -- values and paths

    def apart(self, reader: Reader, words: list[str], place: Place) -> list[str]:
        """The words as sh and bash see them: what a variable or $( ) gives outside quotes is split at its spaces.
        X="dist $HOME/x"; rm -rf $X names two paths. zsh keeps them in one, so the caller judges both readings."""
        if reader.windows:
            return words
        out = []
        for word in words:
            values = self.values(reader, word, place, _SPLIT) if _FILLED_IN.search(word) else []
            out += ([part for value in values for part in value.split(_SPLIT) if part] if any(_SPLIT in value for value in values)
                    else [word])
        return out

    def both(self, reader: Reader, words: list[str], place: Place) -> list[str]:
        apart = self.apart(reader, words, place)
        return words if apart == words else [*words, *apart]

    def values(self, reader: Reader, word: str, place: Place, split: str = "") -> list[str]:
        """What a word can stand for, with variables, ~, {a,b} and simple nested commands filled in. ``split`` is put where
        a value outside quotes comes apart."""
        self.spend()
        if len(word) > _LONGEST:
            return [word.replace(_QUOTE, "")]
        if reader.windows and not place.cmd:  # $f.FullName and $PWD.Path are the path itself
            word = _FULL.sub(r"\1", word)
        ends = " \t\n" + "".join(place.env.get("IFS", [])) if split else ""

        def filled(found: re.Match, value: str) -> str:
            if not split or found[0][0] == _QUOTE:
                return value
            return re.sub(f"[{re.escape(ends.replace(UNKNOWN, ''))}]+", split, value) + (split + UNKNOWN) * (UNKNOWN in ends)

        done, todo = [], [_NESTED.sub(lambda hole: filled(hole, self.answer(reader, self.nested(reader, hole[0][-1]), place)), word)]
        for _ in range(400):
            if not todo:
                break
            text = todo.pop()
            if len(text) > _LONGEST:
                done.append(UNKNOWN)
                continue
            choice = _BRACES.search(text)
            name = None if choice else _VARIABLE.search(text) or (_PERCENT.search(text) if reader.windows else None) or (
                _LOOPED.search(text) if place.cmd else None)
            if choice or name:
                parts = choice[1].split(",") if choice else [filled(name, part) for part in self.variable(reader, name, place)]
                spot = choice or name
                todo += [text[:spot.start()] + part + text[spot.end():] for part in parts]
            elif re.match(r"~(?:[\\/]|$)", text):
                done.append(_as_sh(reader, place.home) + text[1:])
            else:
                text = text if reader.windows else _OTHER_VARIABLE.sub(UNKNOWN, text).replace(_QUOTE, "")
                done.append(UNKNOWN + text if text.startswith("~") else text)
        return done + [UNKNOWN] * bool(todo) or [""]

    def variable(self, reader: Reader, found: re.Match, place: Place) -> list[str]:
        groups = found.groups()
        name = next(part for part in (groups[0], *groups[2:]) if part is not None) if len(groups) > 1 else groups[0]
        change = groups[1] if len(groups) > 1 and groups[1] else ""
        key = "%" + name if found.re is _LOOPED else name.lower() if reader.windows else name
        if name.upper() in ("HOME", "USERPROFILE"):
            values = [_as_sh(reader, place.home)]
        elif change and not re.match(r":?[-?=]|\[", change) or found.re is _LOOPED and re.match(r"%%?~[adpstz]+\w$", found[0]):  # %~dpi: the folder of %i
            values = [UNKNOWN]
        elif key in place.env:
            values = place.env[key]
        elif re.match(r":?[-=]", change):  # ${OUT:-build}, and nothing in this command sets OUT
            return [change.lstrip(":")[1:] if reader.windows else re.sub("[\"']", "", change.lstrip(":")[1:])]
        elif name == "PWD" or reader.windows and key == "pwd":
            values = [_as_sh(reader, place.folder) or UNKNOWN]
        elif name == "CLAUDE_PROJECT_DIR" and self.project:
            values = [_as_sh(reader, self.project)]
        else:
            values = [UNKNOWN]
        return [re.sub(r"[$%{]", UNKNOWN, value) for value in values] or [""]

    def answer(self, reader: Reader, steps: list[Step], place: Place) -> str:
        """What $( ... ) prints, where that is plain; otherwise UNKNOWN."""
        if len(steps) == 1 and steps[0].words and not steps[0].groups:
            words = steps[0].words
            if words == ["pwd"]:
                return _as_sh(reader, place.folder) or UNKNOWN
            if words[0] == "mktemp":
                return OWN
            if words[0] in ("echo", "printf") and len(words) == 2:
                return self.values(reader, words[1], place)[0]
            if words == ["git", "rev-parse", "--show-toplevel"] and place.folder:
                folder = place.folder
                while folder != os.path.dirname(folder) and not os.path.exists(os.path.join(folder, ".git")):
                    folder = os.path.dirname(folder)
                return _as_sh(reader, folder)
        if reader.windows and not place.cmd:
            values = self.values(reader, self.gives(reader, steps, place), place)
            return values[0] if len(values) == 1 else UNKNOWN
        return self.feed(reader, steps, place) if steps and all(step.link in ("", "|") for step in steps) else UNKNOWN

    def feed(self, reader: Reader, line: list[Step], place: Place) -> str:
        """The names a pipeline hands on: OWN when it lists only the project's files, otherwise UNKNOWN."""
        power, starts, own = reader.windows and not place.cmd, [], OWN
        for number, step in enumerate(line):
            self.spend()
            words = self.assign(reader, [word for word in step.words if word not in _KEYWORDS], place.copy())
            blocks = any(shape == "{" for shape, _ in step.groups)
            if power and not number and not blocks:  # 'a','b' | ..., @('a'; 'b') | ..., $d | ..., (gci x).FullName | ...
                value = self.shown(reader, step, words, place)
                if value:
                    if self.any_outside(reader, [value], place):
                        return UNKNOWN
                    continue
                words = self.filled(reader, words, step, place)
            if reader.windows:  # Get-ChildItem -Path:D:\x
                words = [re.sub(r"^-\w+[:=](?=.)", "", word) for word in words if not word.lower().endswith(_SET)]
            name = self.name(reader, words[0], place) if words else ""
            if number and name in _FILTERS:
                if self.renames(reader, name, words[1:], blocks, place, starts):
                    return UNKNOWN
                if name == "xargs" and any(word in ("realpath", "readlink") for word in words):
                    starts = [self.root]
                continue
            if power and number and name in _EACH and len(words) + len(step.groups) == 2:  # ... | % FullName, ... | % { $_.FullName }
                shown = words[1:] or [word if len(group) == 1 and not group[0].groups else "" for _, group in step.groups for word in group[0].words]
                if len(shown) == 1 and re.fullmatch(r"(?:\$_\.|\$PSItem\.|)(?:FullName|Name|PSPath)", shown[0], re.I):
                    continue
            if power and name == "new-temporaryfile" and not words[1:]:
                own = _TEMP
                continue
            listed = name in _LISTS or name == "git" and any(word in _GIT_LISTS for word in words[1:4])
            names = self.both(reader, words[1:], place)
            if name in ("echo", "printf") and not reader.windows:  # whoever reads the line splits it: echo "dist $HOME/x" | xargs rm
                names = [*names, *(part for word in names for value in self.values(reader, word, place) for part in value.split())]
            try:
                if not listed or (blocks if power else step.groups) or self.outside(".", place) or self.any_outside(
                        reader, [word for word in names if not word.startswith("-")], place) or self.follows(reader, name, words[1:], place):
                    return UNKNOWN
            except _TooMany:  # only what deletes these names has to ask: ls **/src/*.py | head does not
                return UNKNOWN
            starts = [] if power else self.starts(reader, name, words[1:], place)
        return own

    def starts(self, reader: Reader, name: str, args: list[str], place: Place) -> list[str]:
        """How the names begin that find, grep or ls prints: find dist writes dist/a, ls -d $PWD/* writes whole paths."""
        plain = args[:next((at for at, word in enumerate(args) if word in ("(", "!") or name in ("find", "gfind") and re.match(r"-\w{2}", word)), len(args))]
        plain = [word for word in plain if not word.startswith("-")]
        if name in ("find", "gfind"):
            plain = plain or ["."]
        elif name in ("fd", "rg", "grep"):
            plain = plain[1:]
        else:
            plain = [word for word in plain if "/" in word or "$" in word or _HOLE.search(word)]
        return [value.rstrip("/") for word in plain for value in self.values(reader, word, place)]

    def shown(self, reader: Reader, step: Step, words: list[str], place: Place) -> str:
        """The value of a PowerShell step that is no command but a value: 'a', 'b' or $d or (gci x).FullName. "" for a command."""
        head = words[0] if words else ""
        if not step.literal and not re.match(r"[$\[@\ue000-\uf8ff]", head) and not (step.groups and step.spots[0][0] == len(step.words) - len(words)):
            return ""
        if step.link == "&":  # & 'C:\x\tool.exe'
            return ""
        return self.worth(reader, words, step, place) or OWN

    def renames(self, reader: Reader, name: str, args: list[str], blocks: bool, place: Place, starts: list[str]) -> bool:
        """Whether a program in the middle of a pipe may hand on other places than the names it got: sed 's|^|../app2/|'.
        ``starts``: how these names begin. What is cut off a whole path, or off the first folder of dist/a, can leave another place."""
        if name == "rg":
            return any(re.match(r"-r|--replace", word) for word in args)
        whole = any(map(_whole, starts))
        if name in ("select", "select-object"):
            return blocks or any(word.endswith("@") or any(map(_LEADS_AWAY.fullmatch, word.split(","))) for word in args)  # @{n='Path'; e={...}}
        if name not in _WRITERS:
            return False
        args = [word.replace(_QUOTE, "") for word in args]
        options = [word for word in args if word.startswith("-") and word != "-"]
        given = [word for word in args if word not in options]
        if name == "xargs":  # xargs echo ../app2/, xargs cat
            at = next((at for at, word in enumerate(args) if self.name(reader, word, place) in _PASSES), None)
            return at is None or any(self.strays(reader, word, place) for word in args[at + 1:] if not word.startswith("-"))
        if name == "tr":
            old, put = (re.sub(r"\\(?:[0-7]{1,3}|[a-z])|\[:\w+:\]", "", word) for word in (given[0], given[-1])) if given else ("", "")
            return bool(re.search(r"[/.~\\$]", put)) or whole and bool(re.search(r"[\w/.]", old)) or any(set(start) <= set(old) for start in starts)
        if name == "cut":  # ./x without its first letter, or without what stands before the dot, is /x
            said = " ".join(args)
            first = re.search(r"-(?:[bc]|-bytes|-characters)[ =]?(\d{1,5})-", said)
            return bool(first and (whole or int(first[1]) - 1 in (1, *map(len, starts))) or re.search(r"-d ?\.", said)
                        or starts and re.search(r"-d ?\w", said) or whole and re.search(r"-d ?/", said) and re.search(r"-f ?[1-]", said))
        scripts, rest, at = [], [], 0
        while at < len(args):
            word, at = args[at], at + 1
            value = re.fullmatch(r"(-[efFv]|--(?:expression|file|assign|field-separator))(?:=?(.+))?", word, re.S)
            if not value or value[1] == "-F" and name == "sed":
                rest += [] if word.startswith("-") and word != "-" else [word]
                continue
            text = value[2] or "".join(args[at:at + 1])
            at += not value[2]
            if value[1] in ("-f", "--file") or value[1] in ("-F", "--field-separator") and re.search(r"\.|^\w{2}" if starts else r"\.", text):
                return True
            if value[1] in ("-v", "--assign") and self.strays(reader, text.partition("=")[2], place):
                return True
            scripts += [text] if name == "sed" else []
        scripts, rest = (scripts, rest) if scripts else (rest[:1], rest[1:])
        if not scripts or rest:  # it reads a file, not what it is handed
            return True
        for text in scripts:
            if name == "sed":
                for found in _PUTS.finditer(text):
                    if self.strays(reader, found[3], place) or not found[3] and _TO_THE_ROOT.search(found[2]) or self.uproots(
                            reader, found[2], found[3], starts, place):
                        return True
                if not _ONLY_CHOOSES.fullmatch(_PUTS.sub("", text)):
                    return True
            elif any(self.strays(reader, found[1] or "", place) for found in re.finditer(r"\"((?:[^\"\\]|\\.)*)\"", text)) or re.search(
                    r"\bENVIRON\b|\bsubstr\([^,()]+,\s*2\s*[,)]|\bg?sub\(\s*/\^(?:[^/]*\w|\\\.|\.)/", text) or whole and re.search(
                    r"\b(?:g|gen)?sub(?:str)?\(", text) or any(int(cut) - 1 in map(len, starts) for cut in re.findall(r"\bsubstr\([^,()]+,\s*(\d{1,5})", text)):
                return True
        return False

    def uproots(self, reader: Reader, old: str, new: str, starts: list[str], place: Place) -> bool:
        """Whether sed's s|old|new| can turn dist/a into /a, or a whole path of the project into one beside it."""
        text = self.values(reader, old, place)[0] if re.search(r"\$[\w{]|" + _HOLE.pattern, old) else old
        if not starts or not text or text.endswith("$"):  # only the end of a name
            return False
        plain = re.sub(r"\\(\W)", r"\1", text)
        if any(map(_whole, starts)):
            own = [self.project, self.root]
            if os.sep == "\\":  # one way to write a folder: $PWD comes with /, the folder that was asked about with \
                plain, *starts = [path.replace("\\", "/") for path in (plain, *starts)]
                own = [path.replace("\\", "/") for path in own]
            if not new and plain.endswith("/") and (plain[0] == "^" or plain.rstrip("/") in [path.rstrip("/") for path in own]):
                return False  # the names stay the same, without their folder
            special = re.search(r"(?<!\\)[.*\[\]^+?(){}|]", text)
            return bool(re.search(r"[\w./]", plain) if special else any(plain in start for start in starts))
        text = text.lstrip("^")
        if new or len(text) > 60 or "(" in text or len(re.findall(r"[*+?{]", text)) > 2:
            return False
        try:
            return any(re.fullmatch(text, start[:60]) for start in starts)
        except re.error:
            return False

    def strays(self, reader: Reader, text: str, place: Place) -> bool:
        """Whether a text put before, into or behind a name can lead out of the project."""
        plain = re.sub(r"\\(\W)", r"\1", re.sub(r"\\[1-9nrt]", "x", text))  # \1 is a part of the name itself, and \/ is /
        if not reader.windows:  # xargs takes "\ " for a space in the name; on Windows it would read as the drive's root
            plain = re.sub(r"\\(?=[\s'\"])", "", plain)
        if re.match(r"\$\{?\w", plain) and plain.endswith("/"):  # "s|^|$PWD/|"
            given = self.values(reader, plain, place)
            if len(given) == 1 and _whole(given[0]) and UNKNOWN not in given[0]:
                return self.outside(given[0], place)
        return bool(re.search(r"\\0|\.\.|[$`]|" + _HOLE.pattern, plain)) or bool(re.match(r"~|/", plain)) or (
            bool(re.search(r"[\\/]", plain)) and self.any_outside(reader, [plain], place))

    def name(self, reader: Reader, word: str, place: Place) -> str:
        """/bin/rm, \\rm, RM.EXE and "rm" are all rm, and python3.12 is python."""
        value = self.values(reader, word, place)[0] if len(word) <= _LONGEST else UNKNOWN
        name = re.sub(r"\.(?:exe|cmd|bat|ps1|com)$", "", re.split(r"[\\/]", value.rstrip("\\/"))[-1].lower())
        return re.sub(r"^(python|node|ruby|perl|php)[\d.]+$", r"\1", name)

    def outside(self, path: str, place: Place) -> bool:
        if not path:
            return False
        if path[0] == OWN:
            return ".." in re.split(r"[\\/]", path)
        if path[0] == UNKNOWN:
            return True
        if os.sep == "/" and re.match(r"[A-Za-z]:|\\\\", path):
            return True  # a Windows path in a command read on a Mac
        path = _native(path)
        if not _whole(path) and (place.folder is None or not _same_drive(path, place.folder)):
            return True
        if (place.folder, path) not in self.known:
            self.spend(4)  # it asks the disk where the links lead
            try:
                self.known[place.folder, path] = self.leads_outside(path, place.folder or "")
            except ValueError:  # no path at all (a NUL character in it)
                self.known[place.folder, path] = True
        return self.known[place.folder, path]

    def leads_outside(self, path: str, folder: str) -> bool:
        whole = os.path.join(folder, path)
        if whole[0] == OWN:
            return ".." in re.split(r"[\\/]", whole)
        if not self.project:
            return True
        # A link inside the project is the project's; what lies behind it is not.
        flat = os.path.normpath(whole)
        through = bool(re.search(r"(?:^|[\\/])\.{0,2}$", path))  # link/ and "." in link are what the link leads to
        real = (os.path.realpath(flat) if through else
                os.path.join(os.path.realpath(os.path.dirname(flat)), os.path.basename(flat)))
        if os.path.normcase(os.path.realpath(flat)) == os.path.normcase(self.root):
            return False
        if not self.within(real) or any((flat + os.sep if through else os.path.dirname(flat) + os.sep).startswith(link + os.sep) for link in self.links):
            return True
        return bool(re.search(r"[*?\[]", flat if through else os.path.dirname(flat))) and self.reaches(flat, through)

    def within(self, real: str) -> bool:
        return (os.path.normcase(real) + os.sep).startswith(os.path.normcase(self.root).rstrip("\\/") + os.sep)

    def reaches(self, flat: str, through: bool) -> bool:
        """Whether a pattern in the folders of a path (*/dist) names something outside the project, through one of its links. Only
        what is really there counts."""
        parts = re.split(r"[\\/]", flat) if os.sep == "\\" else flat.split("/")
        end = len(parts) if through else len(parts) - 1
        first = next(at for at, part in enumerate(parts) if re.search(r"[*?\[]", part))
        todo, seen = [(os.sep.join(parts[:first]) or os.sep, first, False)], set()

        def matches(folder: str, part: str) -> list[tuple[str, os.DirEntry | None]]:
            if not re.search(r"[*?\[]", part):
                self.spend()
                return [(os.path.join(folder, part), None)] if os.path.lexists(os.path.join(folder, part)) else []
            part = part.lower().replace("[^", "[!")
            dots = os.sep == "\\" or part[0] == "."  # in sh * leaves .venv out, and .* finds .. too
            above = [(os.path.dirname(folder), None)] if part[0] == "." and fnmatch.fnmatchcase("..", part) else []
            return above + [(row.path, row) for row in self.entries(folder) if (dots or row.name[0] != ".") and fnmatch.fnmatchcase(row.name.lower(), part)]
        while todo:
            folder, at, out = todo.pop()
            if (folder, at) in seen:
                continue
            seen.add((folder, at))
            if at >= end:
                if out and (through or matches(folder, parts[-1])):
                    return True
                continue
            for path, row in matches(folder, parts[at]):
                link = row is None or _is_link(row)
                if not (os.path.isdir(path) if link else row.is_dir()):  # isdir also bears a link that leads to itself
                    continue
                path = os.path.realpath(path) if link else path
                todo.append((path, at + 1, out or link and not self.within(path)))
                if parts[at] == "**" and not link and at + 1 < end:  # any number of folders, of which a link is not one
                    todo.append((path, at, out))
            if parts[at] == "**":
                todo.append((folder, at + 1, out))
        return False

    def follows(self, reader: Reader, name: str, args: list[str], place: Place) -> bool:
        """Whether find -L, grep -R or fd -L goes through a link that leads out of the project. True too when there are too many
        folders to tell."""
        through = name in _FOLLOWS and any(map(_FOLLOWS[name].fullmatch, args))
        if not self.removes or not through and not (name in ("find", "gfind") and "-H" in args):
            return False
        todo, seen = [], set()
        for start in self.starts(reader, name, args, place) or ["."]:
            if self.outside(start.rstrip("/") + "/", place):
                return True
            todo.append(os.path.realpath(os.path.join(place.folder or "", start)))
        while todo and through:  # find -H goes only through the links it is given
            folder = todo.pop()
            if folder in seen:
                continue
            seen.add(folder)
            try:
                rows = self.entries(folder)
            except _TooMany:
                return True
            for row in rows:
                link = _is_link(row)
                if os.path.isdir(row.path) if link else row.is_dir():
                    path = os.path.realpath(row.path) if link else row.path
                    if not self.within(path):
                        return True
                    todo.append(path)
        return False

    def linked(self, reader: Reader, args: list[str], place: Place) -> None:
        """ln -s ../lib z: from here on z/ is a place outside the project."""
        files = [self.values(reader, word, place)[0] for word in args if not word.startswith("-")]
        if not files or place.folder is None:
            return
        for target in files[:-1] or files:
            name = os.path.basename(target.rstrip("/"))
            link = os.path.join(place.folder, files[-1] if len(files) > 1 else name)
            if len(files) > 1 and os.path.isdir(link):
                link = os.path.join(link, name)
            if self.outside(os.path.join(os.path.dirname(link), target), place):
                self.links.append(os.path.normpath(link))
        self.known.clear()

    def any_outside(self, reader: Reader, words: list[str], place: Place) -> bool:
        # $d[1] and $p.Path give one of the names that the variable holds, which may be .. or ~ as it stands.
        whole = [_MEMBER.sub(r"\1", word) for word in words if _MEMBER.search(word)] if reader.windows and not place.cmd else []
        for word in [*words, *whole]:
            if len(word) > _LONGEST:  # values does not fill it in: $X with thousands of empty variables behind it is still $X
                return True
            for value in self.values(reader, word, place):
                if not reader.windows and _SEVERAL.search(value) and "$" in word:  # d="dist /x"; rm $d
                    if any(self.outside(part, place) for part in _SEVERAL.split(value)):
                        return True
                # PowerShell and cmd read a,b as two names, also when they come out of a variable.
                for part in value.split(",") if reader.windows else (value,):
                    part = part.strip() if reader.windows else part
                    if reader.windows and _AWAY.match(part):
                        return True
                    if reader.windows and re.match(r"~(?:[\\/]|$)", part):
                        part = place.home + part[1:]
                    bare = re.sub(r"^(?:\[[\w.]+\])+(?=.)", "", part) if reader.windows else part  # [IO.FileInfo]'D:\x'
                    if self.outside(part, place) or bare != part and self.outside(bare, place) or reader.windows and _OTHER_DRIVE.match(part):
                        return True
        # @p stands for the values in $p
        return reader.windows and not place.cmd and any(re.fullmatch(r"@\w+", value) for word in words for value in self.values(reader, word, place))

    def move(self, reader: Reader, words: list[str], place: Place, windows: bool, given: list[Step] | None = None) -> None:
        """Follow a cd. ``given``: what stands in brackets behind it, cd (Split-Path ...). Where it leads is None when not certain."""
        name, args, cmd = words[0].lower(), words[1:], windows and place.cmd
        named = [at for at, word in enumerate(args) if word == "-" or not re.fullmatch(r"-[\w-]*|/d" if windows else r"-[\w-]*", word, re.I)]
        target = args[named[0]] if named else None
        sure = not (windows and named and named[0] and re.match(r"-(?!pat|pass|l|ps)", args[named[0] - 1], re.I))  # the value of -StackName
        if windows and target and re.match(r"-\w+[:=].", target):  # -Path:D:\x
            sure, target = bool(re.match(r"-(?:pat|l|ps)", target, re.I)), re.split(r"[:=]", target, maxsplit=1)[1]
        if name.startswith("push"):
            place.back.append(place.folder)
        if given is not None:
            values = [self.answer(reader, given, place) if target is None else UNKNOWN]
        elif target is None:  # cmd only says where it is; PowerShell takes the name from a pipe, or goes home in newer versions
            place.folder = place.folder if cmd else None if windows else place.home
            return
        else:
            values = [UNKNOWN] if target == "-" or not sure or re.fullmatch(r"\+\d*", target) else self.values(reader, target, place)
        if len(values) > 1 and any(self.outside(value, place) for value in values):  # for d in ~ .; do cd $d; ...
            values = [UNKNOWN]
        goes, folder = _native(values[0]), place.folder
        if UNKNOWN in goes or windows and (_OTHER_DRIVE.match(goes) or re.search(r"[%!]" if cmd else r"[\[,]|^@", goes)
                                              or os.sep == "/" and re.match(r"[A-Za-z]:|\\", goes)):
            place.folder = None
        elif goes.startswith(OWN):
            place.folder = goes
        elif _whole(goes):
            stays = cmd and not name.startswith("push") and not any(word.lower() == "/d" for word in args) and (
                folder is None or not _same_drive(os.path.splitdrive(goes)[0], folder))
            place.folder = None if stays else goes.replace("/", os.sep)  # in cmd, cd D:\x without /d does not leave C:
        elif folder is not None:
            place.folder = os.path.normpath(os.path.join(folder, goes)) if not goes or _same_drive(goes, folder) else None

    def drive(self, word: str, place: Place) -> None:
        """D: goes to the folder last used on that drive, which only the shell knows."""
        if place.folder is not None and os.path.splitdrive(place.folder)[0].lower() != word[:2].lower():
            place.folder = None

    # -- one program and its arguments

    def program(self, reader: Reader, words: list[str], step: Step, place: Place, line: list[Step], item: str) -> None:
        apart = self.apart(reader, words, place)
        if apart != words:  # which shell reads it is not known: both ways count
            other = place.copy()
            self.judge(reader, apart or [UNKNOWN], step, other, line, item)
            self.judge(reader, words, step, place, line, item)
            self.perhaps(place, other.folder)
        else:
            self.judge(reader, words, step, place, line, item)

    def judge(self, reader: Reader, words: list[str], step: Step, place: Place, line: list[Step], item: str) -> None:
        if words[0].lstrip(_QUOTE).startswith("$"):  # X="rm -rf"; $X ~/Documents
            words = [*(self.values(reader, words[0], place)[0].split() or [UNKNOWN]), *words[1:]]
        found, windows = self.found, reader.windows
        if windows:
            words = _unglued(words, place)
            if len(words) > 1 and (words[0].lower() == "call" if place.cmd else words[0] == "."):  # . cd D:\x is cd D:\x
                words = _unglued(words[1:], place)
            if _DRIVE.fullmatch(words[0]):
                self.drive(words[0], place)
                return
            if place.cmd and words == [UNKNOWN] or _SETS_FOLDER.search(words[0]):  # %HOMEDRIVE% by itself
                place.folder = None
        name, args = self.name(reader, words[0], place), words[1:]
        if windows and not place.cmd:
            self.forget(name, args, place)
            if name in _DELETES | _MOVES:
                args = self.filled(reader, args, step, place)
                if any(shape == "{" and spot and _NAMES_PATH.fullmatch(step.words[spot - 1].rstrip(":"))
                       for (spot, _), (shape, _) in zip(step.spots, step.groups)):  # gci dist | rm -Path { ... }: worked out for each file
                    found.deletes_outside = True
            if name in _CD | _DELETES | _MOVES:  # Remove-Item @p takes what $p holds
                splat = any(re.fullmatch(r"@\w+", word) for word in args)
                args = ["$" + word[1:] if re.fullmatch(r"@\w+", word) else word for word in args]
                if splat and name in _MOVES:
                    args.append("-Destination")  # which of them is the new place is not known
        if name in _CD:
            given = next((group for shape, group in step.groups if shape == "("), None) if windows else None
            self.move(reader, [name, *args], place, windows, given)
            return
        if name in _POPS:
            place.folder = place.back.pop() if place.back and not args else None  # another stack, or an entry by number
            return
        if name == "read":  # find ... | while read f
            for word in args:
                place.env[word] = [item or UNKNOWN]
            return
        every = [self.values(reader, word, place) for word in args]
        flat, every = [values[0] for values in every], [value for values in every for value in values]  # for d in a b: $d is both
        self.note(name, args, flat, place)
        if name.startswith(UNKNOWN) or not windows and re.search(r"[*?]|(?<!\[)\[[^\]]+\]", name):  # $X -rf ~/Documents, /bin/r? -rf ~/Documents
            if any(re.fullmatch(r"-\w*[rf]\w*|--(?:recursive|force)", word, re.I) for word in flat) and self.any_outside(
                    reader, [word for word in args if not word.startswith("-")], place):
                found.hidden = True
        elif name in ("command", "builtin"):  # command cd ~ moves as cd does
            rest = args[next((at for at, word in enumerate(args) if not word.startswith("-")), len(args)):]
            if rest:
                self.program(reader, rest, step, place, line, item)
        elif name in _WRAPPERS | _RUNNERS or name in ("npm", "pnpm", "yarn", "bun") and args[:1] and args[0] in ("exec", "x", "dlx"):
            self.wrapped(reader, name, args, step, place, line, item)
            started = self.begins(reader, words, step, place)
            if started is not place:
                self.wrapped(reader, name, args, step, started, line, item)
        elif windows and not place.cmd and name in _EACH and any(
                re.fullmatch(r"(?:-m\w*[:=])?(?:delete|moveto)", word, re.I) for word in flat):  # gci D:\x | % Delete
            if self.outside(item or UNKNOWN, place) or self.items(reader, step, line, place, item):  # a text has no such method
                found.deletes_outside = True
        elif name in _DELETES | _MOVES:
            given = place.cmd and name in _DELETES and any(shape == "(" for shape, _ in step.groups)
            if given or self.any_outside(reader, self.sources(reader, name, args, step, place, item), place):
                found.deletes_outside = True
        elif name in ("find", "gfind", "fd"):
            self.find(reader, name, args, step, place, line)
        elif name in _SHELLS:
            self.shell(reader, args, flat, step, place, line)
        elif name in _POWERSHELLS or name == "cmd":
            self.windows_shell(name, every, place)
            if every[-1:] == ["-"] or not any(re.match(r"/{1,2}[ck]" if name == "cmd" else r"[-/](?:c|f|e(?:c|n|$))", word, re.I) for word in every):
                inside = place.copy()  # echo 'Remove-Item x' | pwsh -Command -
                inside.cmd = name == "cmd"
                alone = all(word[:1] in ("-", "/") for word in every)
                for text in (*step.texts, *(self.sent if alone else self.piped)(reader, line, place)):
                    self.script(reader, _HOLE.sub(UNKNOWN, text), inside.copy(), True)
            started = self.begins(reader, words, step, place)
            if started is not place:
                self.windows_shell(name, every, started)
        elif name == "forfiles":  # it runs the command once for each file, in the folder of that file
            text = next((flat[at + 1] for at, word in enumerate(flat[:-1]) if re.fullmatch(r"/{1,2}c", word, re.I)), "")
            started = self.begins(reader, words, step, place).copy()
            started.cmd = True
            self.text(text, started, True)
        elif name in _EVALS:
            if windows and not flat:  # 'Remove-Item x' | iex, iex (irm https://...)
                for text in self.sent(reader, line, place) if line else (
                        len(step.groups) == 1 and self.piped(reader, step.groups[0][1], place) or self.filled(reader, args, step, place)):  # iex (gc a.ps1 -Raw)
                    self.script(reader, text, place, windows)
            found.hidden = found.hidden or self.holds(reader, step, place)  # eval "$(curl ...)"
            self.text(" ".join(flat), place, windows)
            if every != flat:
                self.text(" ".join(every), place.copy(), windows)
        elif name == "trap" and args:
            self.text(_HOLE.sub(UNKNOWN, args[0]), place.copy(), False)
        elif name in _CODE:
            # In code that stands in single quotes $ is a sign of that language: node -e 'fs.rmSync(`${dir}/x`)'
            flat = [value if not re.search(r"[\s(;]", word) else value.replace(UNKNOWN, "${x}") if windows else
                    self.values(reader, re.sub("(?<!\x04)[$]", _DOLLAR, word), place)[0].replace(_DOLLAR, "$") for word, value in zip(args, flat)]
            self.code(name, flat, step, place, item, self.piped(reader, line, place) if set(flat) - {"-", "/dev/stdin", "-u"} or step.texts else
                      self.sent(reader, line, place))
        elif name in _AWKS:  # awk 'BEGIN { system("rm -rf ...") }'
            self.code(name, ["-e", " ".join(flat)], step, place, "")
        elif name == "git":
            self.git(reader, args, place)
        elif name == "ssh":  # another computer: nothing there is this project
            at = 0
            while at < len(flat) and flat[at].startswith("-"):
                at += 2 if flat[at][1:] in tuple("bcDEeFIiJLlmOopQRSWw") else 1
            for text in (" ".join(flat[at + 1:]), *step.texts):
                self.text(text, Place(None, UNKNOWN), False)
        elif name in ("rsync", "robocopy"):
            files = [word for word in args if not re.match(r"-|/[A-Za-z]+(?::\w*)?$", word)]
            if any(re.match(r"--del|--remove-source|/(?:mir|purge|move?)$", word, re.I) for word in flat) and (
                    any(re.match(r"[\w.@-]{2,}:", word) for word in files) or self.any_outside(reader, files, place)):
                found.deletes_outside = True
        elif name in _PACKS and any(map(_PACKS[name][0].fullmatch, flat)):  # zip -m x.zip a: a is gone afterwards
            files = [word for at, word in enumerate(args) if not word.startswith("-") and not (name == "tar" and at and re.fullmatch(r"-\w*f|--file", args[at - 1]))]
            if self.any_outside(reader, files[_PACKS[name][1]:], place):
                found.deletes_outside = True
        elif name == "ln":
            self.linked(reader, args, place)
        elif name in ("source", ".") and args and (args[0] in reader.streams or args[0] == "/dev/stdin"):  # source <(echo "...")
            for text in self.streamed(reader, args[0], place) if args[0] in reader.streams else [*step.texts, *self.sent(reader, line, place)]:
                self.script(reader, _HOLE.sub(UNKNOWN, text), place, windows)
        elif name == "osascript":
            self.applescript("\n".join([*args, *step.texts]), place)
        elif (name in _DISKS or name.startswith(("mkfs", "newfs")) or name == "diskutil" and _ASKING_DISK.search(" ".join(flat))
              or name == "format" and any(re.fullmatch(r"[A-Za-z]:", word) for word in flat)
              or name == "dd" and any(re.match(r"of=(?:/dev/(?!null)|\\\\)", word) for word in flat)):
            found.deletes_outside = True
        else:  # docker run ... /bin/rm -rf /x: a delete program given by its full path
            at = next((at for at, word in enumerate(flat) if re.search(r"[\\/](?:rm|rmdir|unlink|shred|srm)$", word)), None)
            if at is not None:
                self.program(reader, args[at:], step, place, line, item)

    def bracket_words(self, groups: list[tuple[str, list[Step]]]) -> list[str]:
        """The words in brackets, also in brackets within them: Delete((Join-Path $HOME x)). A block in them is a command of its own."""
        self.spend()
        return [word for _, group in groups for part in group for word in (
            *part.words, *self.bracket_words([row for row in part.groups if row[0] == "("]))]

    def note(self, name: str, args: list[str], flat: list[str], place: Place) -> None:
        """Keep the command in plain spelling for owner_trust's own patterns (publishing, messages, credentials)."""
        plain, skip = [], False
        for word in flat:
            if skip or word in _VALUES:
                skip = not skip
            elif not word.startswith("-"):
                plain.append(word)
        self.found.said.append(" ".join([name, *plain]))
        if name in ("echo", "printf", "git"):
            return
        files = plain[1:] if name in ("grep", "egrep", "rg", "sed", "awk") else plain
        moved = place.folder if place.folder and place.folder[0] != OWN and place.folder != self.start else ""
        self.found.touches += [os.path.join(moved, word) if moved else word for word in files]

    def sources(self, reader: Reader, name: str, args: list[str], step: Step, place: Place, item: str) -> list[str]:
        """What a delete removes or a move takes away: the paths it names, or what a pipe hands it when it names none."""
        windows, power = reader.windows, reader.windows and not place.cmd
        slashes = r"/{1,2}-?[A-Za-z](?::[\w-]*)?" if name in ("del", "erase", "rd", "rmdir") or place.cmd and name == "move" else r"(?!)"
        moves, named, plain, into, at = name in _MOVES, [], [], False, 0
        while at < len(args):
            word, at = args[at], at + 1
            if not word.startswith("-") or word == "-":
                plain += [] if re.fullmatch(slashes, word) else [word]
                continue
            if word == "--":
                plain += args[at:]
                break
            key, sign, value = re.fullmatch(r"(-[^:=]*)([:=]?)(.*)", word, re.S).groups()
            path, target = power and _NAMES_PATH.fullmatch(key), moves and (
                _INTO.fullmatch(key) if power else re.fullmatch(r"-[^\Wt]*t|--t[\w-]*", key))
            if power and _OPTION.fullmatch(key) or path or target:
                if not value and not re.match(r"-[A-Za-z]", "".join(args[at:at + 1])):
                    value, at = "".join(args[at:at + 1]), at + 1
                into = into or bool(target)
                named += [value] if path and value else []
            elif moves and not power and re.match(r"-[^\Wt]*t.", word):  # mv -tfolder x
                into = True
            elif power and sign and not value and "".join(args[at:at + 1]).lower() in _SET:  # -Confirm: $false
                at += 1
            elif value and value.lower() not in _SET and not (power and _ON_OFF.fullmatch(key)) and re.fullmatch(r"-\w+", key):
                named.append(value)
        if moves and not into and plain:
            alone = windows and not named and len(plain) == 1 and step.link != "|"  # Move-Item D:\x brings it here
            plain = plain if alone else plain[:-1]
        listed = [*named, *plain]
        return [part for word in listed for part in word.split(",") if part] if windows and listed else listed or [item]

    def wrapped(self, reader, name, args, step, place, line, item) -> None:
        """sudo rm, env X=1 rm, xargs rm: judge the program they start."""
        if name == "env" and any(re.match(r"-S|--split-string", word) for word in args):  # env -S "rm -rf x"
            self.text(" ".join(re.sub(r"^(?:-S|--split-string=?)", "", self.values(reader, word, place)[0]) for word in args), place.copy(), False)
            return
        if name in ("start", "start-process"):  # -ArgumentList '/c','rd x'
            args = [part for word in args for part in word.split(",") if part]
        seen = 0
        for at, word in enumerate(args):
            if _ASSIGN.match(word) or self.name(reader, word, place) not in _RULED:
                continue
            rest = args[at:]
            if name in ("xargs", "gxargs", "parallel"):
                listed = item or UNKNOWN
                mark = next((option[2:] or args[spot + 1] for spot, option in enumerate(args[:at])
                             if option.startswith(("-I", "-J")) and spot + 1 < len(args)), "{}" if name == "parallel" else "")
                rest = ([part.replace(mark, listed) for part in rest] if mark and any(mark in part for part in rest)
                        else [*rest, listed])
            self.program(reader, rest, step, place, line, item)
            seen += 1
            if seen > 3 or self.name(reader, word, place) in _WRAPPERS | _RUNNERS:
                return  # otherwise look on: in "sudo -u node rm x" the first name is not the program

    def find(self, reader, name, args, step, place, line) -> None:
        starts = []
        for word in args:
            if word in ("(", "!") or name != "fd" and word.startswith("-") and word not in ("-H", "-L", "-P", "-E", "-X", "-d", "-s", "-x", "-f"):
                break
            if not word.startswith("-"):
                starts.append(word)
        listed = UNKNOWN if self.any_outside(reader, starts or ["."], place) or name == "fd" and self.outside(".", place) or self.follows(
            reader, name, args, place) else OWN
        if "-delete" in args and listed == UNKNOWN:
            self.found.deletes_outside = True
        for at, word in enumerate(args):
            if word in (("-x", "-X", "--exec", "--exec-batch") if name == "fd" else ("-exec", "-execdir", "-ok", "-okdir")):
                rest = []
                for part in args[at + 1:]:
                    if part in (";", "+"):
                        break
                    rest.append(part.replace("{}", listed))
                if rest:
                    self.program(reader, rest if name != "fd" or listed in "".join(rest) else [*rest, listed], step, place.copy(), line, listed)

    def shell(self, reader, args, flat, step, place, line) -> None:
        for at, word in enumerate(args):
            if re.fullmatch(r"-\w*c\w*", word) and at + 1 < len(args):
                inside = place.copy()
                given = [self.values(reader, part, place) for part in args[at + 2:]]
                script = _HOLE.sub(lambda hole: self.answer(reader, self.nested(reader, hole[0]), place), args[at + 1])
                for name in [name for name in inside.env if name.isdigit() or name in "@*"]:
                    del inside.env[name]
                # A function has words of its own, and set gives new ones; set -euo pipefail does not.
                if given and not re.search(r"\bset\s(?!\s*[-+][A-Za-z]+(?:\s+[-+][A-Za-z]+)*(?:\s+pipefail)?\s*(?:[;&|\n]|$))|\(\s*\)|\bfunction\b", script):
                    rest = [value for values in given[1:] for value in values]
                    inside.env.update({str(number): rest if number and "shift" in script else values for number, values in enumerate(given)})
                    inside.env["@"] = inside.env["*"] = rest
                self.script(reader, script, inside, False)
                return
        file = next((word for word in args if not word.startswith("-")), None)
        texts = [*step.texts, *(text for word in (file, *step.files) if word in reader.streams for text in self.streamed(reader, word, place)),
                 *(self.sent if file is None or "-s" in args else self.piped)(reader, line, place)]
        for text in texts:
            self.script(reader, _HOLE.sub(UNKNOWN, text), place.copy(), False)

    def script(self, reader: Reader, text: str, place: Place, windows: bool) -> None:
        """A text that a shell runs. When nothing of it is known, Neyvia cannot tell what will happen."""
        plain = text.strip()
        if plain and len(plain) < 200 and set(self.values(reader, plain, place)) == {UNKNOWN}:  # sh -c "$(curl ...)"
            self.found.hidden = True
        self.text(text, place, windows)

    def fetched(self, reader: Reader, steps: list[Step], place: Place) -> bool:
        """Whether what these steps write comes from another computer or out of a code: Neyvia cannot read it."""
        for step in steps:
            self.spend()
            for at, word in enumerate(step.words):
                name = self.name(reader, word.rpartition("=")[2] if reader.windows and word[0:1] == "$" else word, place)
                if name in _FETCHES or name in _DECODES and any(re.fullmatch(_DECODES[name], option) for option in step.words[at + 1:] or [""]):
                    return True
                if not (word in _KEYWORDS or name in _WRAPPERS or _ASSIGN.match(word) or re.match(r"[-\d$&=\[]", word)):
                    break
            if any(map(_FETCHING.search, step.words)) or self.holds(reader, step, place):
                return True
        return False

    def holds(self, reader: Reader, step: Step, place: Place) -> bool:
        """The same for what is filled into this step: $(curl ...), (irm ...), or a variable that was set to it."""
        words = [*step.words, *step.texts, *step.files]
        names = {name for word in words for found in _VARIABLE.finditer(word) for name in found.group(1, 3, 4) if name} if place.fetched else set()
        return (bool({name.lower() if reader.windows else name for name in names} & place.fetched)
                or any(self.fetched(reader, self.nested(reader, hole), place) for word in words for hole in _HOLE.findall(word))
                or any(self.fetched(reader, group, place) for _, group in step.groups))

    def keeps(self, reader: Reader, step: Step, place: Place) -> None:
        """Remember which variables this step sets to such a text."""
        if reader.windows:
            names = {name for name, _ in (self.target(step.words) or ([], "", []))[0]}
        else:
            names = {found[1] for found in map(_ASSIGN.match, step.words) if found}
        if names and self.fetched(reader, [step], place):
            place.fetched |= names
        elif not place.branches:
            place.fetched -= names

    def sent(self, reader: Reader, line: list[Step], place: Place) -> list[str]:
        """The script a shell reads from a pipe; UNKNOWN when it comes from a program that may write anything (curl, sed, awk)."""
        return self.piped(reader, line, place) or [UNKNOWN] * bool(line)

    def streamed(self, reader: Reader, hole: str, place: Place) -> list[str]:
        """The same for bash <( ... )."""
        steps = self.nested(reader, hole)
        return self.sent(reader, steps, place) if steps and all(step.link in ("", "|") for step in steps) else [UNKNOWN]

    def piped(self, reader: Reader, line: list[Step], place: Place) -> list[str]:
        """The text that the step before writes, where it is plain: echo "..." | sh, cat <<EOF | sh, '...' | iex."""
        line = list(line)
        while len(line) > 1 and line[-1].words and not line[-1].texts and (
                self.name(reader, line[-1].words[0], place) == "tee" or line[-1].words == ["cat"]):  # they hand on what they get
            line.pop()
        if not line or not line[-1].words:
            return []
        step, words = line[-1], line[-1].words
        name = self.name(reader, words[0], place)
        if name in ("echo", "printf", "cat", "write-output") or reader.windows and name in ("get-content", "gc", "type"):
            words = words[2:] if name == "echo" and re.fullmatch(r"-[neE]+", "".join(words[1:2])) else words[1:]
            if len(words) == 1 and re.fullmatch(r"\x04?\$(?:\w+|\{\w+\})", words[0]):  # echo "$X" | python
                return self.values(reader, words[0], place)
            return ["\n".join([" ".join(words), *step.texts]).replace(_QUOTE, "")]
        if not reader.windows or place.cmd or step.groups or len(words) > 1 or not (step.literal or words[0][:1] == "$"):
            return []
        return self.values(reader, words[0], place)

    def windows_shell(self, name: str, flat: list[str], place: Place) -> None:
        place = place.copy()
        place.cmd = name == "cmd"
        for at, word in enumerate(flat):
            rest = " ".join(flat[at + 1:])
            if name == "cmd":
                if re.match(r"/{1,2}[ckr]", word, re.I):  # /c"rd x" is one word
                    text = " ".join([*filter(None, [re.sub(r"^/+.", "", word)]), *flat[at + 1:]])
                    self.text(text, place.copy(), True)
                    # cmd drops the ^ of c^d, and a comma or semicolon is a space to it: cd,/d,D:\x
                    plain = re.sub(r"(\"[^\"]*\")|\^(\w)|[,;]", lambda found: found[1] or found[2] or " ", text)
                    if plain != text:
                        self.text(plain, place.copy(), True)
                    return
            elif re.fullmatch(r"[-/](?:e|ec|en\w*)", word, re.I):
                try:
                    self.text(base64.b64decode(rest.split(" ")[0], validate=True).decode("utf-16-le"), place.copy(), True)
                except ValueError:
                    self.found.hidden = True
                return
            elif re.fullmatch(r"[-/]c(?:o\w*)?", word, re.I):
                self.text(rest, place.copy(), True)
                return
            elif re.fullmatch(r"[-/]f(?:i\w*)?", word, re.I):
                return
            elif not word.startswith("-"):
                self.text(" ".join(flat[at:]), place.copy(), True)

    def code(self, name: str, flat: list[str], step: Step, place: Place, item: str, piped: list[str] = []) -> None:
        """Code given on the command line: python -c "...", node -e "...", python <<EOF, echo "..." | python."""
        inline = [at for at, word in enumerate(flat) if at and re.fullmatch(r"-\w*[ceEpr]|--eval|--print|eval", flat[at - 1])
                  or re.match(r"-\w.*[\s(;]", word)]  # python -c"..."
        given = [word for at, word in enumerate(flat) if at not in inline and not word.startswith("-") and word != "/dev/stdin"
                 and flat[at - 1:at] not in (["-W"], ["-X"])]
        template = _LITERAL if name.startswith("py") or name in _AWKS else _TEMPLATE
        for text in [*(flat[at] for at in inline), *step.texts, *(piped if not inline and not given else [])]:
            if text == UNKNOWN:  # curl ... | python3 -
                self.found.hidden = True
            literals = [next(part for part in found.groups() if part is not None).replace("\\\\", "\\") for found in template.finditer(text)]
            kept = _CODE_MOVED.sub(lambda move: move[0] if self.outside(re.sub(r"^~(?=/)", lambda _: place.home, next(filter(None, move.groups()), "?")), place) else "", text)
            moves = [_CODE_MOVES, *([_CODE_MOVES_EACH] if re.search(r"\bpathlib\b", text) else [])]
            changes = bool(_CODE_DELETES.search(text)) or any(pattern.search(kept) for pattern in moves)
            if changes and (
                    _CODE_HOME.search(text) or self.outside(".", place) or item == UNKNOWN
                    or any(self.outside(part, place) for word in given for part in word.split(","))  # python -c "...rmtree(sys.argv[1])" ~/Documents
                    or any(self.outside(place.home + path[1:] if path.startswith("~") else path, place) for path in map(_as_path, literals))
                    or any(self.outside(one + "/", place) for found in template.finditer(_CODE_LINK.sub("", text)) for one in found.groups()
                           if one and re.fullmatch(r"[\w@-][\w.@-]{0,99}", one))):
                self.found.deletes_outside = True
            elif changes and _finds_its_way(text, kept, moves):
                self.found.hidden = True
            if _CODE_SHELL.search(text):
                for literal in [*literals[:50], " ".join(literals)]:
                    kept, self.found.clear = self.found.clear, True
                    self.text(literal, place.copy(), False)
                    self.found.clear = kept  # a piece of code need not read as a command

    def git(self, reader: Reader, args: list[str], place: Place) -> None:
        where, at = place.copy(), 0
        while at < len(args) and args[at].startswith("-"):
            if args[at] in ("-C", "--work-tree") and at + 1 < len(args):
                self.move(reader, ["cd", args[at + 1]], where, False)
            elif args[at].startswith("--work-tree="):
                self.move(reader, ["cd", args[at].partition("=")[2]], where, False)
            at += 2 if args[at] in _GIT_VALUES else 1
        verb, rest = (args[at].lower() if at < len(args) else ""), args[at + 1:]
        flat = [self.values(reader, word, where)[0] for word in rest]
        if verb not in ("commit", "tag", "log", "grep", "notes", "merge", "stash", "shortlog"):
            self.found.said.append(" ".join(["git", verb, *flat]))
        files = [word for word in rest if not word.startswith("-")]
        if verb == "push":
            self.found.pushes.append((where.folder, " ".join([*(word for word in args[:at] if "url" in word.lower()), *flat])))
        elif verb == "send-email":
            self.found.sends = True
        elif verb in ("clean", "rm") and (self.outside(".", where) or self.any_outside(reader, files, where)):
            self.found.deletes_outside = True
        elif verb == "worktree" and files[:1] == ["remove"] and self.any_outside(reader, files[1:], where):
            self.found.deletes_outside = True

    def applescript(self, text: str, place: Place) -> None:
        for found in re.finditer(r"do shell script\s+\"((?:[^\"\\]|\\.)*)\"", text, re.I):
            self.text(re.sub(r"\\(.)", r"\1", found[1]), place.copy(), False)
        if re.search(r"\b(?:delete|erase)\b|\bempty\b[^\n]*\btrash\b|\bmove\b[^\n]*\bto\b", text, re.I):
            self.found.deletes_outside = True
        if re.search(r"\bsend\b|\boutgoing message\b", text, re.I):
            self.found.sends = True


def read(command: str, *, project: str, folder: str = "", windows: bool = False) -> Reading:
    """What ``command`` would do when it starts in ``folder`` of ``project``."""
    start = folder or project or OWN
    judge = _Judge(project, start)
    judge.removes = bool(_REMOVES.search(str(command)))
    judge.found.clear = not re.search("[\x02-\x06\ue000-\uf8ff]", str(command))  # the letters this module marks words with
    try:
        judge.text(str(command or ""), Place(start, os.path.expanduser("~")), windows)
    except RecursionError:
        judge.found.clear = False
    except (_TooMuch, OSError):  # OSError: a folder on a drive that does not answer
        judge.found.hidden = True
    return judge.found


def unwrapped(command: str) -> tuple[str, bool] | None:
    """The command in /bin/zsh -lc '...' or pwsh -NoProfile -Command '...', and whether PowerShell reads it, when that is all there
    is and nothing around it is filled in first. Codex sends every command so; what is asked about must not depend on it."""
    if not re.match(r"\s*(?:\"[^\"\n]*\"|'[^'\n]*'|[^\s\"']+)\s+-", command):
        return None
    reader = Reader(command, False)
    try:
        steps = reader.steps()
    except RecursionError:
        return None
    step = steps[0] if len(steps) == 1 else Step()
    if not reader.clear or reader.nested or step.files or step.texts or step.groups or len(step.words) < 3 or _QUOTE in step.words[-1]:
        return None
    first, *options, script = step.words
    name = re.sub(r"\.exe$", "", re.split(r"[\\/]", first)[-1].lower())
    if name in _SHELLS - {"su", "fish"} and len(options) == 1 and re.fullmatch(r"-[il]*c", options[0]):
        return script, False
    if name in _POWERSHELLS and re.fullmatch(r"(?:-(?:nop\w*|nol\w*|noni\w*) )*-c(?:ommand)?", " ".join(options), re.I):
        return script, True
    return None


def only_powershell(command: str) -> bool:
    """Whether sh could do nothing with this command: each program in it is a cmdlet (Remove-Item) or a value ($out = ...).
    zsh, the usual shell of a Mac, runs rm for $out=rm, so a value without spaces around its = has no words after it."""
    reader = Reader(str(command or ""), False)

    def nothing(steps: list[Step]) -> bool:
        return all(not step.texts and not step.files and all(nothing(group) for _, group in step.groups) and (
            not step.words or bool(re.fullmatch(r"(?:\$\w+=)?[A-Z][a-z]+-[A-Z][A-Za-z]+", step.words[0]))
            or len(step.words) == 1 and bool(re.fullmatch(r"\$\w+=[^{}]*", step.words[0]))
            or step.words[1:2] == ["="] and bool(re.fullmatch(r"\$\w+", step.words[0]))) for step in steps)
    try:
        return nothing(reader.steps()) and all(map(nothing, reader.nested)) and reader.clear and bool(reader.text.strip())
    except RecursionError:
        return False


def repeatable(command: str, *, project: str, folder: str = "", windows: bool = False) -> bool:
    """Whether this exact text means the same action each time, so two approvals of it may stand for the next one.

    Only plain commands, alone or after ``cd <folder of the project> &&``: nothing filled in while it runs, no pipe, second
    command, or output file. Not a delete, a download, a stop, a program that runs another one, or a copy to a place outside the
    project, and not a script file of the project, which can be rewritten between two runs.
    """
    if not project or len(command) > 500 or re.search(r"[$`]|%\w+%", command):
        return False
    judge, place = _Judge(project, folder or project), Place(folder or project, os.path.expanduser("~"))
    try:
        reader = Reader(command, windows)
        steps = reader.steps()
        first = steps[0].words if len(steps) == 1 and reader.clear and not steps[0].files else []
        name = judge.name(reader, first[0], place) if first else ""
        if len(first) == 3 and (name in _SHELLS and re.fullmatch(r"-\w*c", first[1])
                                or name in _POWERSHELLS and re.fullmatch(r"-c(?:ommand)?", first[1], re.I)):
            reader = Reader(first[2], name in _POWERSHELLS)  # Codex sends every command as zsh -lc '...'
            steps = reader.steps()
        return bool(steps) and reader.clear and not reader.nested and all(_plain(judge, reader, step, place) for step in steps)
    except (RecursionError, _TooMuch, OSError):
        return False


def _plain(judge: _Judge, reader: Reader, step: Step, place: Place) -> bool:
    if step.link not in ("", "&&") or step.groups or step.texts or any(path.lower() not in _NOWHERE for path in step.files):
        return False
    words = judge.assign(reader, list(step.words), place)
    if not words or words[0].lower() in _KEYWORDS | {"for", "case", "function", "select"}:
        return False
    if reader.windows:
        words = _unglued(words, place)
        if _DRIVE.fullmatch(words[0]):
            judge.drive(words[0], place)
            return not judge.outside(".", place)
    name, args = judge.name(reader, words[0], place), words[1:]
    if name in _CD:
        judge.move(reader, [name, *args], place, reader.windows)
        return not judge.outside(".", place)
    if name in _EVERY_TIME or name.startswith(("mkfs", "newfs")) or "=" in name:
        return False
    if re.search(r"[\\/]", words[0]) and not judge.outside(words[0], place):
        return False  # a program file of the project
    named = [word for word in args if not word.startswith("-")]
    if name in _WRITES and judge.any_outside(reader, named, place) and (
            name not in ("sed", "gsed") or any(re.match(r"-\w*i|--in-place", word) for word in args)):
        return False  # cp a.txt ~/.zshrc: a.txt can be another text the next time
    if name in _CODE:
        return bool(args) and (args[0] in ("-m", "-c", "-e", "--test", "--version", "-V", "-v") or name in ("bun", "deno") and args[0] == "test")
    if name in ("find", "gfind"):
        return not any(word == "-delete" or re.match(r"-(?:exec|ok|fprint|fls)", word) for word in args)
    if name == "git":
        at = 0
        while at < len(args) and args[at].startswith("-"):
            at += 2 if args[at] in _GIT_VALUES else 1
        return at < len(args) and args[at].lower() not in _GIT_EVERY_TIME
    if name in _RUNNERS and named[:1] == ["run"] and any(re.search(r"\.\w+$", word) for word in named[1:]):
        return False  # uv run a.py: a script file, as above
    if name in _RUN_FILES and any(_SCRIPT.search(word) for word in named):
        return False  # go run a.go, java -jar a.jar
    return not (name in ("npm", "pnpm", "yarn", "bun", "uv") and named[:1] and named[0] in ("exec", "x", "dlx", "tool"))

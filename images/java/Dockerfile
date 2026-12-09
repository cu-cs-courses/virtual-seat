# One student's exam IDE: VS Code in the browser (code-server) on the lab's
# JDK, Temurin 25, with the Java extension baked in. No network of its own at
# run time and no extension gallery, so nothing inside can reach an AI; an
# exam whose seats.yml names hosts under `egress:` reaches those, and only
# those, through its egress proxy.
FROM codercom/code-server:latest

USER root
RUN apt-get update \
    && apt-get install -y --no-install-recommends curl ca-certificates \
    && rm -rf /var/lib/apt/lists/*
RUN mkdir -p /opt/jdk \
    && curl -fsSL "https://api.adoptium.net/v3/binary/latest/25/ga/linux/x64/jdk/hotspot/normal/eclipse" \
       | tar -xz -C /opt/jdk --strip-components=1 \
    && /opt/jdk/bin/java -version
ENV JAVA_HOME=/opt/jdk
ENV PATH=/opt/jdk/bin:${PATH}

USER coder
# Java language support from Open VSX; the gallery is switched off at run time.
RUN code-server --install-extension redhat.java \
    && code-server --install-extension vscjava.vscode-java-debug \
    && code-server --install-extension vscjava.vscode-java-test \
    || echo "an extension did not install; the editor and the terminal still work"

# Start the Java extension when the seat opens, not when the first .java file
# does. It waits for a build file or an open Java file by default, and an
# exam's seats may have neither until the student clicks one, so the language server's
# start, 4-11 s in an exam's first minute, came after the README instead of
# during it (measured 2026-10-27: Java ready 0.3 s after the file opened, from
# 4.4 s). The edit is to the extension's own manifest, which a new version
# could reshape: the grep then fails the build rather than ship a seat that
# quietly starts late. No extension, no edit, as the step above allows.
RUN for p in /home/coder/.local/share/code-server/extensions/redhat.java-*/package.json; do \
        [ -f "$p" ] || continue; \
        sed -i 's|"activationEvents": \[|"activationEvents": [\n\t\t"workspaceContains:**/*.java",|' "$p" \
        && grep -q 'workspaceContains:\*\*/\*\.java' "$p" || exit 1; \
    done

# The seat's settings, settings.json: the folder is ours, so no workspace
# trust (in Restricted Mode the Java extension runs without the debugger and
# there is no Run button); files save as they are typed, since what is in the
# seat at the bell is what gets marked; the README opens first; the language
# server's heap is bounded so that ten of them fit the machine; no welcome
# page, tips, release notes or telemetry; the dark theme; and the built-in AI chat switched
# off: the seat has no route to any model, and a Chat panel on a No-AI exam is
# not something a student should be looking at. And a quieter editor (Artem,
# 2026-11-22): no minimap, breadcrumbs, parameter-name hints, colouring from the
# language server, highlighting of the word under the cursor, or lightbulb, each
# of which costs the page work on every keystroke (README section 5).
# java.debug.settings.showToString is preset because the debugger writes it on
# the first Run; that write is a java.* configuration change, and the Java
# extension answers every such change with "configuration changed, please
# reload" (measured 2026-10-07: the toast five seconds after Run, gone by
# twenty-five). Preset, nothing is written and nothing is asked. Run's output
# goes to the Debug Console rather than a terminal: there every stack frame
# carries a MidtermTest.java:NN link that opens the line, which a terminal
# cannot offer without Ctrl+click.
COPY --chown=coder:coder settings.json /home/coder/.local/share/code-server/User/settings.json

# Maven's proxy, for the Java extension's import of a pom.xml: the exam's
# egress proxy, by the name it has on the seats' network.
COPY --chown=coder:coder maven-settings.xml /home/coder/.m2/settings.xml

# The typing probe (probe.js, README section 6): a script beside the workbench's
# own, which the page's CSP admits as 'self'. It asks the desk once and stops
# unless the exam's seats.yml says `probe: true`, so a seat without it behaves
# as before. The page is code-server's template; a version that reshapes it
# fails the grep, and the build, rather than ship a seat without the probe.
USER root
COPY probe.js /usr/lib/code-server/lib/vscode/out/vs/code/browser/workbench/probe.js
RUN f=/usr/lib/code-server/lib/vscode/out/vs/code/browser/workbench/workbench.html \
    && sed -i 's|\(<script type="module" src="{{WORKBENCH_WEB_BASE_URL}}/out/vs/code/browser/workbench/workbench.js"></script>\)|\1\n\t<script src="{{WORKBENCH_WEB_BASE_URL}}/out/vs/code/browser/workbench/probe.js"></script>|' "$f" \
    && grep -q 'workbench/probe.js' "$f" \
    && chmod 644 /usr/lib/code-server/lib/vscode/out/vs/code/browser/workbench/probe.js
USER coder

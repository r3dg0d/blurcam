pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import Quickshell
import Quickshell.Io
import "BlurCamPlan.js" as Plan

ApplicationWindow {
    id: root

    title: qsTr("BlurCam · Masked file command preview")
    width: 550
    height: 660
    visible: BlurCamPreviewState.shown

    readonly property string executable: Quickshell.env("BLURCAM_BIN") || "blurcam"
    readonly property var plan: Plan.maskedFilePlan(source.text, destination.text, rectangles.text)
    property string phase: "idle"
    readonly property bool checking: phase === "starting" || phase === "running"
    property string availability: ""
    property string commandText: ""

    function finishCheck(message: string): void {
        deadline.stop();
        phase = "idle";
        availability = message;
    }

    function checkCli(): void {
        if (!visible || checking || probe.running)
            return;
        availability = qsTr("Checking local CLI…");
        phase = "starting";
        deadline.interval = 650;
        deadline.restart();
        // No user values are sent to the process. This read-only command
        // lists compiled effect names; it never opens media or enumerates devices.
        probe.exec([executable, "effects", "--names"]);
    }

    function reset(): void {
        source.clear();
        destination.clear();
        rectangles.clear();
        commandText = "";
        finishCheck("");
        if (probe.running)
            probe.running = false;
    }

    onClosing: BlurCamPreviewState.shown = false
    onVisibleChanged: {
        if (visible)
            Qt.callLater(function() { if (root.visible) source.forceActiveFocus(Qt.TabFocusReason); });
        else
            reset();
    }

    Shortcut {
        sequence: "Escape"
        context: Qt.WindowShortcut
        onActivated: BlurCamPreviewState.shown = false
    }

    Timer {
        id: deadline
        onTriggered: {
            root.finishCheck(root.phase === "starting" ? qsTr("BlurCam CLI unavailable.")
                             : qsTr("The CLI check timed out."));
            if (probe.running)
                probe.running = false;
        }
    }

    Process {
        id: probe
        stdout: StdioCollector { id: response }
        onStarted: {
            if (root.phase !== "starting") {
                probe.running = false;
                return;
            }
            root.phase = "running";
            deadline.interval = 2000;
            deadline.restart();
        }
        onExited: (code, status) => {
            if (root.phase === "starting")
                root.finishCheck(qsTr("BlurCam CLI unavailable."));
            else if (root.phase === "running") {
                if (code !== 0 || status !== 0) {
                    root.finishCheck(qsTr("The CLI check failed."));
                    return;
                }
                const names = response.text.trim().split("\n");
                const plausible = response.text.length <= 2048 && names.length <= 64
                    && names.includes("censor") && names.every(name => /^[a-z][a-z0-9-]{0,31}$/.test(name));
                root.finishCheck(plausible
                    ? qsTr("BlurCam CLI responded. Media, model and option support were not checked.")
                    : qsTr("The CLI returned an unexpected effect list."));
            }
        }
    }

    ScrollView {
        id: scroll
        anchors.fill: parent
        contentWidth: availableWidth
        padding: 16

        ColumnLayout {
            width: scroll.availableWidth
            spacing: 12

            Label { text: qsTr("Masked file command"); font.bold: true; font.pixelSize: 22 }
            Label {
                Layout.fillWidth: true
                wrapMode: Text.WordWrap
                text: qsTr("Build an argument list only. No media is read or exported, and no camera is opened.")
                textFormat: Text.PlainText
            }
            TextField {
                id: source
                objectName: "blurcamPlanSource"
                Layout.fillWidth: true
                placeholderText: qsTr("/path/to/source.mp4")
                Accessible.name: qsTr("Input video path")
                onTextChanged: root.commandText = ""
            }
            TextField {
                id: destination
                objectName: "blurcamPlanDestination"
                Layout.fillWidth: true
                placeholderText: qsTr("/path/to/masked.mkv")
                Accessible.name: qsTr("New MKV output path")
                onTextChanged: root.commandText = ""
            }
            TextField {
                id: rectangles
                objectName: "blurcamPlanRectangles"
                Layout.fillWidth: true
                placeholderText: qsTr("X,Y,WIDTH,HEIGHT; X,Y,WIDTH,HEIGHT")
                Accessible.name: qsTr("Fixed rectangles from the upper left, separated by semicolons")
                onTextChanged: root.commandText = ""
            }
            Label {
                Layout.fillWidth: true
                wrapMode: Text.WordWrap
                text: qsTr("Coordinates are decoded pixels from the top left. Masks do not follow movement. This preview cannot check dimensions or coverage.")
                textFormat: Text.PlainText
            }
            Label {
                objectName: "blurcamPlanValidation"
                Layout.fillWidth: true
                visible: text.length > 0 && (source.text || destination.text || rectangles.text)
                wrapMode: Text.WordWrap
                text: root.plan.error
                textFormat: Text.PlainText
            }
            RowLayout {
                Layout.fillWidth: true
                Button {
                    objectName: "blurcamPreviewArgs"
                    text: qsTr("Preview arguments")
                    enabled: !root.plan.error
                    onClicked: root.commandText = JSON.stringify([root.executable].concat(root.plan.args), null, 2)
                }
                Button {
                    objectName: "blurcamProbeCli"
                    text: qsTr("Check local CLI")
                    enabled: !root.checking && !probe.running
                    onClicked: root.checkCli()
                }
                Button {
                    objectName: "blurcamClosePlan"
                    text: qsTr("Close")
                    onClicked: BlurCamPreviewState.shown = false
                }
            }
            Label {
                objectName: "blurcamCliStatus"
                Layout.fillWidth: true
                visible: text.length > 0
                wrapMode: Text.WordWrap
                text: root.availability
                textFormat: Text.PlainText
            }
            Label {
                visible: root.commandText.length > 0
                text: qsTr("Argument list (JSON, not shell syntax)")
            }
            TextArea {
                objectName: "blurcamCommandText"
                Layout.fillWidth: true
                visible: text.length > 0
                text: root.commandText
                textFormat: TextEdit.PlainText
                wrapMode: TextEdit.WrapAnywhere
                font.family: "monospace"
                Accessible.name: qsTr("Read-only export arguments")
                readOnly: true
                selectByMouse: true
            }
        }
    }
}

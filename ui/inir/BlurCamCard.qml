import QtQuick
import QtQuick.Controls

ToolButton {
    objectName: "blurcamOpenPlan"
    property string iiSlot: ""
    property string irisSlot: ""
    property var targetScreen

    implicitWidth: 250
    implicitHeight: 46
    focusPolicy: Qt.StrongFocus
    text: qsTr("BlurCam · Masked file preview")
    Accessible.name: qsTr("Open BlurCam masked file command preview")
    Accessible.description: qsTr("Preview only. Does not open a camera or file.")
    onClicked: BlurCamPreviewState.shown = true
}

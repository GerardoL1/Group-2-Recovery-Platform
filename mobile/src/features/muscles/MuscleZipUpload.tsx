/**
 * "Upload a recording (.zip)" on the muscle test screen, for a test recorded away from the app. Reads what's in
 * the zip first, asks which recording when there's more than one, then lets the person check the time and the
 * hold length before saving. The server processes it the same way as a live test.
 */
import { useEffect, useState } from 'react';
import { StyleSheet, View } from 'react-native';

import { Button } from '../../components/Button';
import { Chips } from '../../components/Editors';
import { ListRow } from '../../components/ListRow';
import { LiveText } from '../../components/LiveText';
import { Notice } from '../../components/Notice';
import { Panel } from '../../components/Panel';
import { SectionHeader } from '../../components/SectionHeader';
import { HOLD_SECONDS, MuscleTest, muscleLabel, patchSpot, Side, TestWhen } from '../../lib/muscleTests';
import { previewMuscleZip, saveMuscleZip, ZipRecording } from '../../lib/usbMuscleTestSource';
import { errorText } from '../../lib/useLoad';
import { useSession } from '../../state/session';
import { DateTimeField } from '../train/DateTimeField';
import { Box } from '../train/LogWorkoutScreen';

type Props = {
  file: Blob; when: TestWhen; workoutId: string | null; muscle: string; side: Side;
  onSaved: (test: MuscleTest) => void; onCancel: () => void;
};

export function MuscleZipUpload({ file, when, workoutId, muscle, side, onSaved, onCancel }: Props) {
  const { userId } = useSession();
  const [recordings, setRecordings] = useState<ZipRecording[] | null>(null);
  const [picked, setPicked] = useState<string | null>(null);
  const [date, setDate] = useState('');
  const [time, setTime] = useState('');
  const [hold, setHold] = useState(String(HOLD_SECONDS));
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);

  function choose(r: ZipRecording) {
    setPicked(r.name);
    const [d, t] = r.recorded_at.split('T');
    setDate(d);
    setTime(t);
  }

  useEffect(() => {
    let live = true;
    previewMuscleZip(userId, file).then(
      (list) => {
        if (!live) return;
        setRecordings(list);
        if (list.length === 1) choose(list[0]);
      },
      (e) => live && setError(errorText(e)),
    );
    return () => {
      live = false;
    };
  }, [userId, file]);

  const holdSeconds = Number(hold);
  const holdError = hold && !(holdSeconds > 0 && holdSeconds <= 60) ? 'Type the hold length in seconds.' : undefined;

  async function save() {
    if (!picked || !date || !time || !hold || holdError) return;
    setSaving(true);
    setError(null);
    try {
      onSaved(await saveMuscleZip(userId, file, {
        recording: picked, holdSeconds, recordedAt: `${date}T${time}`, when, workoutId, muscle, side,
      }));
    } catch (e) {
      setError(errorText(e));
      setSaving(false);
    }
  }

  return (
    <View>
      {!recordings && !error ? <LiveText variant="body" color="textSecondary" style={styles.space16}>Reading the zip…</LiveText> : null}
      {recordings && recordings.length > 1 ? (
        <View style={styles.space24}>
          <SectionHeader title="Which recording?" />
          <Chips name="Which recording?" value={picked}
            options={recordings.map((r) => ({ value: r.name, label: `${r.name} (${Math.round(r.seconds)} s)` }))}
            onPick={(name) => choose(recordings.find((r) => r.name === name)!)} />
        </View>
      ) : null}
      {picked ? (
        <View style={styles.space24}>
          <SectionHeader title="Check the details" />
          <View style={styles.fields}>
            <DateTimeField id="zip-date" label="Recorded on" mode="date" value={date} onChange={setDate} />
            <DateTimeField id="zip-time" label="At" mode="time" value={time} onChange={setTime} />
            <Box id="zip-hold" label="Hold length" spoken="Hold length, in seconds" value={hold} onChange={setHold}
              placeholder="6" unit="seconds" number editable={!saving} error={holdError} />
          </View>
          <Panel style={styles.space16}>
            <ListRow label={`${muscleLabel(muscle)} patch`} value={patchSpot(side, muscle)} />
          </Panel>
        </View>
      ) : null}
      {error ? (
        <View style={styles.space16}>
          <Notice type="warning" label="Couldn’t use this zip" live>{error}</Notice>
        </View>
      ) : null}
      <View style={styles.actions}>
        {picked ? <Button title={saving ? 'Saving…' : 'Save the test'} onPress={save} disabled={saving || !!holdError} /> : null}
        <Button title="Cancel" kind="text" onPress={onCancel} />
      </View>
    </View>
  );
}

const styles = StyleSheet.create({
  space16: { marginTop: 16 },
  space24: { marginTop: 24 },
  fields: { gap: 16 },
  actions: { marginTop: 28, gap: 12 },
});
